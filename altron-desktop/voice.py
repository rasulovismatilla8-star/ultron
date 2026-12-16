"""Голосовой движок ULTRON (работает на ПК, офлайн, кроме голоса edge-tts).

Как это устроено:
1. Микрофон постоянно пишет звук кусочками по 0,1 с.
2. Лёгкий офлайн-распознаватель Vosk (маленькая русская модель) слушает только
   громкие кусочки и ищет в них имя «Альтрон».
3. Если похоже — записываем фразу до паузы и проверяем точным Whisper.
   Двойная проверка = мало ложных срабатываний. Ничего не уходит в интернет.
4. Окно появляется, звучит сигнал, Альтрон выполняет команду или отвечает голосом.
5. Потом ещё несколько секунд слушает продолжение, затем прячется в трей.
"""
import asyncio
import collections
import difflib
import json
import logging
import queue
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import numpy as np

import config
import llm
import persona
import speech

log = logging.getLogger("altron.voice")

SR = 16000
BLOCK = 1600  # 0,1 с
WAKE_STRIP = re.compile(
    r"^\W*(?:(?:эй|хей|окей|ок|hey|ok|okay)\W+)?(?:ультрон\w*|ультра\s?он|ультра|альтрон\w*|алтрон\w*|олтрон\w*|"
    r"эльтрон\w*|аль\s?трон\w*|ultron|altron)"
    r"[\s,.!?:;—-]*", re.I)

# Имя в любом месте фразы (Whisper пишет имена правильно — помогает подсказка с именами)
NAME_ANY_RE = re.compile(
    # только форма обращения («Альтрон, …»), а не случайное слово из чужой речи
    r"(?<![а-яёa-z])(альтрона?|алтрон|ультрон|ultron|altron)(?![а-яёa-z])", re.I)

# Имена, на которые откликается ассистент, и как маленькая модель Vosk их «слышит»
# (проверено на синтезированной речи и собрано из журнала: «ультра он», «джервис», «вишен»…)
WAKE_NAMES = {"ultron": "альтрон"}
VOSK_ALIASES = {
    "ultron": {"ультрон", "ультрона", "ультроном",
               # старое имя — вдруг скажешь по привычке
               "альтрон", "альтрона", "альтроном", "алтрон", "алтрона", "итрон", "атрон", "альтруизм", "эльтрон",
               "альтро", "альтран", "альтрам", "антрон", "ольтрон", "олтрон"},
}
WEAK_ALIASES: dict = {}
PREFIXES = {"ultron": ("ультр", "альтр", "алтр", "олтр", "ultr", "altr", "oltr")}


def wake_match(text: str) -> tuple[float, str | None]:
    """Насколько текст похож на одно из имён (0..1) и чьё это имя. Проверяет слова и пары слов («ультра он»)."""
    words = re.findall(r"[а-яёa-z]+", text.lower().replace("ё", "е"))
    best, who = 0.0, None
    cands = words + [a + b for a, b in zip(words, words[1:])]
    for w in cands:
        if len(w) < 4 or len(w) > 11:
            continue
        for key, target in WAKE_NAMES.items():
            r = difflib.SequenceMatcher(None, w, target).ratio()
            if w.startswith(PREFIXES[key]) and len(w) <= len(target) + 3:   # «ультрамарин» — не имя
                r = max(r, 0.9)
            if w in VOSK_ALIASES[key]:
                r = max(r, 0.95)
            if w in WEAK_ALIASES.get(key, ()):
                r = max(r, 0.8)
            if r > best:
                best, who = r, key
    return best, who


def wake_score(text: str) -> float:
    return wake_match(text)[0]


def strip_wake(text: str) -> str:
    t = WAKE_STRIP.sub("", text.strip())
    return t.strip(" ,.!?—-")


def _load_vosk_model(Model, path):
    """Vosk (C++) не открывает пути с русскими буквами. Открываем модель по относительному пути
    из её родительской папки; если не вышло — копируем модель в папку с латинским путём."""
    import os
    import shutil
    path = path.resolve()
    if str(path).isascii():
        return Model(str(path))
    old = os.getcwd()
    try:
        os.chdir(path.parent)
        return Model(path.name)
    except Exception as e:
        log.warning("vosk relative load failed: %s", e)
    finally:
        os.chdir(old)
    alt = Path(os.getenv("LOCALAPPDATA", "C:/")) / "ALTRON" / "vosk-small-ru"
    if not alt.exists():
        shutil.copytree(path, alt)
    return Model(str(alt))


def rms(block: np.ndarray) -> float:
    return float(np.sqrt(np.mean(block.astype(np.float32) ** 2))) if block.size else 0.0


class VoiceEngine:
    def __init__(self, ui):
        self.ui = ui                       # объект с методами show(), hide(), emit(dict), notify(text)
        self.frames: queue.Queue = queue.Queue(maxsize=600)
        self.barge: queue.Queue = queue.Queue(maxsize=300)    # звук во время речи — для перебивания
        self.now_saying = ""
        from clap import ClapDetector
        self.clap = ClapDetector(config.get_float("CLAP_SENSITIVITY"))
        self._clap_on = config.get_bool("CLAP_ENABLED")
        self.on_activate = None              # приложение задаёт: что показать при хлопках (панель)
        self.requests: queue.Queue = queue.Queue()
        self.ring = collections.deque(maxlen=25)   # последние 2,5 с — чтобы не потерять начало фразы
        self.paused = False
        self.running = True
        self.speaking = False
        self.interrupt = threading.Event()   # «замолчи»: нажата кнопка стоп / Esc / Ctrl+Alt+S
        self.mode = "wake"
        self.noise = 200.0
        self.vosk = None
        self.rec = None
        self.mic_ok = False
        self.mic_error = ""
        self.last_wake = 0.0
        self.speak_lock = threading.Lock()
        self.tts_pool = ThreadPoolExecutor(max_workers=2)
        self.port = int(config.get("ALTRON_PORT"))
        self.stream = None

    # ------------------------------------------------------------ статус
    def info(self) -> dict:
        return {"running": True, "paused": self.paused, "mic": self.mic_ok, "mic_error": self.mic_error,
                "mic_name": getattr(self, "device_name", ""),
                "wake_enabled": config.get_bool("WAKE_ENABLED"), "wake_model": self.vosk is not None,
                "mode": self.mode}

    def set_paused(self, value=None) -> bool:
        self.paused = (not self.paused) if value is None else bool(value)
        self.ui.emit({"type": "state", "state": "sleeping" if self.paused else "idle"})
        log.info("mic paused=%s", self.paused)
        return self.paused

    # ------------------------------------------------------------ микрофон
    def _callback(self, indata, frames, t, status):
        block = indata[:, 0]
        peak = int(np.abs(block).max()) if block.size else 0
        now = time.time()
        if peak > 3:
            self.last_sound = now
            self.ever_sound = True
        if self.speaking and not self.paused and config.get_bool("BARGE_IN"):
            try:
                self.barge.put_nowait(block.copy())     # пока говорим — слушаем только «Альтрон» / «стоп»
            except queue.Full:
                pass
            return
        if self.paused or self.speaking:
            return
        try:
            self.frames.put_nowait(block.copy())
        except queue.Full:
            pass

    @staticmethod
    def input_devices() -> list:
        """Список микрофонов (через MME — он принимает 16 кГц у любого устройства)."""
        import sounddevice as sd
        out = []
        skip = ("стерео микшер", "stereo mix", "переназначение", "sound mapper", "primary sound")
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] < 1 or sd.query_hostapis(d["hostapi"])["name"] != "MME":
                continue
            if any(x in d["name"].lower() for x in skip):
                continue
            out.append({"index": i, "name": d["name"]})
        return out

    def _pick_device(self):
        want = config.get("MIC_DEVICE").strip()
        if want and want.lower() != "auto":
            for d in self.input_devices():
                if want.lower() in d["name"].lower() or want == str(d["index"]):
                    return d["index"]
        return None  # микрофон Windows по умолчанию

    def _open_mic(self, device=None):
        import sounddevice as sd
        while self.running:
            try:
                dev = device if device is not None else self._pick_device()
                self.stream = sd.InputStream(samplerate=SR, channels=1, dtype="int16", blocksize=BLOCK,
                                             callback=self._callback, device=dev)
                self.stream.start()
                self.device_name = sd.query_devices(dev if dev is not None else sd.default.device[0])["name"]
                self.mic_ok, self.mic_error = True, ""
                self.opened_at = self.last_sound = time.time()
                log.info("microphone opened: %s", self.device_name)
                return
            except Exception as e:
                self.mic_ok, self.mic_error = False, str(e)
                log.warning("microphone error: %s (retry in 10s)", e)
                time.sleep(10)

    @staticmethod
    def _probe(index: int) -> int:
        import sounddevice as sd
        try:
            r = sd.rec(int(SR * 1.2), samplerate=SR, channels=1, dtype="int16", device=index)
            sd.wait()
            return int(np.abs(r[SR // 5:, 0]).max())
        except Exception:
            return 0

    def _reopen(self, device=None):
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass
        self._open_mic(device)

    def _watch_mic(self):
        """Следит за микрофоном: переоткрывает при обрыве; если он «молчит» (одни нули) —
        пробует другие входы, а если все молчат — предупреждает пользователя."""
        warned = False
        last_probe = 0.0
        while self.running:
            time.sleep(5)
            if self.stream is None:
                continue
            if not self.stream.active and not self.paused:
                log.warning("microphone stream stopped, reopening")
                self._reopen()
                continue
            # Шумоподавление (AMD/Realtek) выдаёт абсолютную тишину, когда в комнате тихо, —
            # это нормально. Тревога только если микрофон ни разу не дал звука за 10 минут.
            if getattr(self, "ever_sound", False):
                silent_for = 0
            else:
                silent_for = time.time() - getattr(self, "opened_at", time.time())
            if silent_for < 600:
                if self.mic_error.startswith("Микрофон молчит"):
                    self.mic_error = ""
                    log.info("microphone has signal again")
                warned = False
                continue
            if time.time() - last_probe < 300 or self.speaking:
                continue
            last_probe = time.time()
            if config.get("MIC_DEVICE").strip().lower() not in ("", "auto"):
                found = None
            else:
                self.stream.stop()
                found = None
                for d in self.input_devices():
                    if d["name"] == getattr(self, "device_name", None) and len(self.input_devices()) > 1:
                        continue
                    if self._probe(d["index"]) > 30:
                        found = d
                        break
                self.stream.start()
            if found:
                log.info("switching to working microphone: %s", found["name"])
                self._reopen(found["index"])
                self.ui.notify("ULTRON", f"Переключился на микрофон: {found['name']}")
                continue
            self.mic_error = ("Микрофон молчит: проверь, не выключен ли он клавишей на ноутбуке "
                              "или в Параметры → Система → Звук → Ввод")
            if not warned:
                warned = True
                log.warning("all microphones are silent")
                self.ui.notify("ULTRON: микрофон молчит",
                               "Проверь клавишу отключения микрофона и Параметры → Звук → Ввод.")
                self.ui.emit({"type": "sys", "text": self.mic_error})

    def flush(self):
        try:
            while True:
                self.frames.get_nowait()
        except queue.Empty:
            pass

    # ------------------------------------------------------------ модели
    def _load_models(self):
        try:
            from vosk import KaldiRecognizer, Model, SetLogLevel
            SetLogLevel(-1)
            self.vosk = _load_vosk_model(Model, config.ROOT / "models" / "vosk-small-ru")
            self.rec = KaldiRecognizer(self.vosk, SR)
            log.info("vosk loaded")
        except Exception as e:
            log.error("vosk load failed: %s", e)
        try:
            speech.whisper_model()
        except Exception as e:
            log.error("whisper load failed: %s", e)
        threading.Thread(target=self._prepare_greetings, daemon=True).start()

    def _prepare_greetings(self):
        """Заранее озвучиваем приветствия всех персонажей, чтобы они звучали мгновенно."""
        self.greetings = {}
        for key, p in persona.PERSONAS.items():
            for text in p["greet"] + [p["greet_en"]]:
                for _ in range(5):
                    try:
                        data, mime = asyncio.run(speech.synth(text, mood="calm", who=key))
                        self.greetings[(key, text)] = speech.decode_to_pcm(data, mime)
                        break
                    except Exception:
                        time.sleep(2)

    def greet(self, english=False):
        self.interrupt.clear()
        key = persona.current_key()
        p = persona.current()
        text = p["greet_en"] if english else random.choice(p["greet"])
        self.ui.emit({"type": "persona", **persona.info()})
        self.ui.emit({"type": "start"})
        self.ui.emit({"type": "emotion", "emotion": "calm"})
        self.ui.emit({"type": "delta", "text": text})
        self.ui.emit({"type": "done"})
        pcm = getattr(self, "greetings", {}).get((key, text))
        if pcm is not None:
            self.play(*pcm)
        else:
            self.say(text, mood="calm")

    STARTUP_LINES = [
        "Босс, я на связи. Давайте начнём работу — что вы хотите?",
        "Босс, я на связи. Все системы готовы. С чего начнём?",
        "Босс, я на связи. Давайте начнём работу. Чем займёмся?",
    ]

    def startup_greeting(self):
        """При запуске приложения: «Босс, я на связи…» — и сразу слушаем задачу."""
        text = random.choice(self.STARTUP_LINES)
        self.ui.show(auto_hide=False)
        self.ui.emit({"type": "persona", **persona.info()})
        self.ui.emit({"type": "start"})
        self.ui.emit({"type": "emotion", "emotion": "calm"})
        self.ui.emit({"type": "delta", "text": text})
        self.ui.emit({"type": "done"})
        self.say(text, mood="calm")
        if self.interrupt.is_set():
            return
        self.ui.emit({"type": "state", "state": "listening"})
        cmd = self.listen_phrase(timeout=8)
        cmd = strip_wake(cmd) if cmd else ""
        if cmd:
            self.converse(cmd, follow_up=True)
        else:
            self.ui.emit({"type": "state", "state": "idle"})
            self.ui.hide_later()

    # ------------------------------------------------------------ главный цикл
    def start(self):
        threading.Thread(target=self._main, name="voice", daemon=True).start()

    # ------------------------------------------------------------ перебивание голосом
    # Пока Альтрон говорит, отдельный маленький распознаватель слушает ТОЛЬКО имя и стоп-слова.
    # Ограниченный словарь устойчив к собственной речи из колонок (проверено на синтезированной речи):
    #   «Альтрон» (Vosk слышит как «альт» + «трон») → замолкает и слушает новую команду;
    #   «Альтрон, стоп» / отдельное «стоп», «хватит», «замолчи», «подожди» → просто замолкает.
    BARGE_GRAMMAR = ["альт", "трон", "стоп", "хватит", "замолчи", "подожди", "тихо", "достаточно", "спасибо", "[unk]"]
    BARGE_STOP = {"стоп", "хватит", "замолчи", "подожди", "тихо", "достаточно", "спасибо"}

    def _barge_check(self, words: list):
        """words: [(слово, уверенность)] одного отрезка речи → None | "stop" | "listen"."""
        ws = [w for w, c in words]
        name = any(ws[i] == "альт" and ws[i + 1] == "трон" and words[i][1] >= 0.9 and words[i + 1][1] >= 0.9
                   for i in range(len(ws) - 1))
        saying = (getattr(self, "now_saying", "") or "").lower().replace("ё", "е")
        stops = [w for w, c in words if w in self.BARGE_STOP and w not in saying]
        if name and stops:
            return "stop"
        if name:
            return "listen"
        # одиночное стоп-слово: отрезок из одного слова, сказанного уверенно
        if len(words) == 1 and stops and words[0][1] >= 0.95:
            return "stop"
        return None

    def _barge_loop(self):
        from vosk import KaldiRecognizer
        rec = KaldiRecognizer(self.vosk, SR, json.dumps(self.BARGE_GRAMMAR, ensure_ascii=False))
        rec.SetWords(True)
        was = False
        while self.running:
            try:
                f = self.barge.get(timeout=0.3)
            except queue.Empty:
                if was and not self.speaking:
                    rec.Reset()
                    was = False
                continue
            was = True
            if not rec.AcceptWaveform(f.tobytes()):
                continue
            words = [(w["word"], w.get("conf", 0)) for w in json.loads(rec.Result()).get("result", [])]
            what = self._barge_check(words) if words else None
            if not what or not self.speaking:
                continue
            log.info("barge-in %s: %s (saying %r)", what, words, getattr(self, "now_saying", "")[:60])
            self.stop_speaking()
            rec.Reset()
            if what == "listen":
                self.requests.put(("listen",))

    def _main(self):
        self._load_models()
        self._open_mic()
        threading.Thread(target=self._watch_mic, daemon=True).start()
        if self.vosk is not None:
            threading.Thread(target=self._barge_loop, name="barge-in", daemon=True).start()
        if config.get_bool("STARTUP_GREETING"):
            self.requests.put(("startup",))
        quiet_frames = 0
        while self.running:
            try:
                req = self.requests.get_nowait()
                self._handle_request(req)
                continue
            except queue.Empty:
                pass
            try:
                f = self.frames.get(timeout=0.2)
            except queue.Empty:
                continue
            self.ring.append(f)
            # два хлопка → как «Ультрон, я пришёл» (детектор дешёвый: ~0,1 мс на блок)
            self._clap_n = getattr(self, "_clap_n", 0) + 1
            if self._clap_n % 50 == 1:                       # настройки перечитываем раз в 5 с, а не каждый блок
                self._clap_on = config.get_bool("CLAP_ENABLED")
                self.clap.set_sensitivity(config.get_float("CLAP_SENSITIVITY"))
            if self._clap_on and self.clap.feed(f):
                log.info("double clap detected")
                self.requests.put(("clap",))
                continue
            while self.clap.debug:                           # почему громкий удар не засчитан — для настройки
                why = self.clap.debug.popleft()[1]
                if time.time() - getattr(self, "_clap_log_ts", 0) > 10:   # не чаще раза в 10 с — не засорять журнал
                    self._clap_log_ts = time.time()
                    log.info("clap ignored: %s", why)
            level = rms(f)
            if level < self.noise * 2.5:
                self.noise = 0.97 * self.noise + 0.03 * max(level, 30)
            if not config.get_bool("WAKE_ENABLED") or self.rec is None:
                continue
            # Vosk кормим только когда есть звук (+ немного тишины после, чтобы он «дослушал»)
            if level > self.noise * 1.8 + 80:
                quiet_frames = 0
            else:
                quiet_frames += 1
            if quiet_frames > 8:
                if quiet_frames == 9:
                    self.rec.Reset()
                continue
            data = f.tobytes()
            if self.rec.AcceptWaveform(data):
                text = json.loads(self.rec.Result()).get("text", "")
            else:
                text = json.loads(self.rec.PartialResult()).get("partial", "")
            if text and self._vosk_hit(text):
                self.rec.Reset()
                self._on_wake(text)
                self.rec.Reset()

    def _vosk_hit(self, text: str) -> bool:
        s = config.get_float("WAKE_SENSITIVITY")
        thr = 0.5 + 0.4 * s           # 0.3 → 0.62 (ловит всё), 0.55 → 0.72, 0.9 → 0.86 (строго)
        sc, who = wake_match(text)
        if sc >= thr - 0.08:
            log.info("vosk heard %r score=%.2f thr=%.2f who=%s", text, sc, thr, who)
        self.last_vosk_score, self.last_vosk_who = sc, who
        return sc >= thr and time.time() - self.last_wake > 1.5

    def _handle_request(self, req):
        kind = req[0]
        try:
            if kind == "listen":
                self.ui.show(auto_hide=False)
                self.beep()
                text = self.listen_phrase(timeout=7)
                if text:
                    self.converse(strip_wake(text) or text, follow_up=True)
                else:
                    self.ui.emit({"type": "state", "state": "idle"})
            elif kind == "confirm":
                self.ui.emit({"type": "state", "state": "listening"})
                text = self.listen_phrase(timeout=6) or "нет"
                self.ui.emit({"type": "confirm_done"})
                self.converse(text, confirm_id=req[1], follow_up=False)
            elif kind == "ask":
                self.converse(req[1], confirm_id=req[2], follow_up=False, typed=True)
            elif kind == "startup":
                self.startup_greeting()
            elif kind == "clap":
                # активация хлопками: ядро на панели «вспыхивает», Альтрон здоровается и слушает
                self.ui.emit({"type": "activate", "by": "clap"})
                if self.on_activate:
                    self.on_activate()
                self.converse("я пришёл", follow_up=True, typed=True)
        except Exception:
            log.exception("request failed")
            self.ui.emit({"type": "state", "state": "idle"})

    # ------------------------------------------------------------ активация
    def _on_wake(self, vosk_text: str):
        self.last_wake = time.time()
        threading.Thread(target=self._warmup, daemon=True).start()   # «будим» ядро заранее
        strong = getattr(self, "last_vosk_score", 0) >= 0.88
        preroll = list(self.ring)
        if strong:
            # уверенно услышали имя — реагируем СРАЗУ: окно + сигнал, а фразу дослушиваем потом
            self.ui.show(auto_hide=True)
            self.ui.emit({"type": "state", "state": "listening"})
            self.beep()
        audio = self.record(preroll=preroll, wait_speech=False, max_len=12)
        text = ""
        if audio is not None:
            self.ui.emit({"type": "state", "state": "thinking"})
            try:
                text = speech.transcribe(audio, context=self.context())
            except Exception as e:
                log.warning("whisper failed, trusting vosk: %s", e)
                text = vosk_text
        s = config.get_float("WAKE_SENSITIVITY")
        score, who = wake_match(text) if text else (0, None)
        named = NAME_ANY_RE.search(text) if text else None
        log.info("wake check: whisper=%r score=%.2f strong=%s who=%s named=%s", text, score, strong, who, bool(named))
        # Whisper пишет имена правильно (у него подсказка с именами), поэтому после него — только строгая проверка
        if (text and not named) or (not text and not strong):
            # Whisper не услышал имени — это был телевизор/видео/разговор рядом: ничего не делаем
            log.info("false wake ignored")
            if strong:
                self.ui.emit({"type": "state", "state": "idle"})
                self.ui.hide_later(0.3)
            self.flush()
            return
        if named:
            # всё, что прозвучало ДО имени (2,5 с «предзаписи»), к команде не относится
            who = persona.which(named.group(1)) or who
            text = text[named.start(1):]
        # персонаж один — Альтрон
        who = persona.called(text) or (who if score >= 0.8 else None) or getattr(self, "last_vosk_who", None)
        if who and who != persona.current_key():
            persona.set_current(who)
            log.info("persona -> %s (wake word)", who)
            self.ui.emit({"type": "persona", **persona.info()})
        if not strong:
            self.ui.show(auto_hide=True)
            self.beep()
        command = strip_wake(text)
        if not command:
            self.greet(english=False)  # имя одинаково звучит на обоих языках — отвечаем по-русски
            self.ui.emit({"type": "state", "state": "listening"})
            command = self.listen_phrase(timeout=6)
            command = strip_wake(command) if command else ""
        if not command:
            self.ui.emit({"type": "state", "state": "idle"})
            self.ui.hide_later()
            return
        self.converse(command, follow_up=True)

    @staticmethod
    def context() -> str:
        """Последние реплики разговора — подсказка Whisper, о чём сейчас речь."""
        try:
            import memory
            return " ".join(m["content"] for m in memory.get()["messages"][-3:])[-400:]
        except Exception:
            return ""

    def _warmup(self):
        try:
            asyncio.run(llm.warmup())
        except Exception:
            pass

    # ------------------------------------------------------------ запись
    def record(self, preroll=None, wait_speech=True, timeout=6.0, max_len=15.0):
        """Пишет фразу до паузы. Возвращает float32-массив 16 кГц или None (тишина)."""
        frames = list(preroll or [])
        started = not wait_speech
        silence = max(0.4, config.get_float("SILENCE_SECONDS"))
        thr = max(self.noise * 2.6, 350)
        t0 = last_voice = time.time()
        pre = collections.deque(maxlen=4)
        if wait_speech:
            self.flush()
        while self.running:
            if wait_speech and not started and not self.requests.empty():
                return None  # пользователь написал текст или нажал кнопку — не ждём голос
            try:
                f = self.frames.get(timeout=0.3)
            except queue.Empty:
                if time.time() - t0 > timeout:
                    return None
                continue
            lv = rms(f)
            self.ui.level(min(1.0, lv / 4000))
            now = time.time()
            if lv > thr:
                if not started:
                    frames.extend(pre)
                started = True
                last_voice = now
            if started:
                frames.append(f)
            else:
                pre.append(f)
                if now - t0 > timeout:
                    self.ui.level(0)
                    return None
            if started and now - last_voice > silence:
                break
            if now - t0 > max_len:
                break
        self.ui.level(0)
        if not frames:
            return None
        return np.concatenate(frames).astype(np.float32) / 32768.0

    def listen_phrase(self, timeout=6.0) -> str:
        self.ui.emit({"type": "state", "state": "listening"})
        audio = self.record(wait_speech=True, timeout=timeout)
        if audio is None or len(audio) < SR * 0.3:
            return ""
        self.ui.emit({"type": "state", "state": "thinking"})
        try:
            return speech.transcribe(audio, context=self.context())
        except Exception as e:
            log.warning("stt failed: %s", e)
            self.ui.emit({"type": "toast", "text": "Распознавание речи недоступно"})
            return ""

    # ------------------------------------------------------------ диалог
    def ask(self, text: str, confirm_id=None):
        self.requests.put(("ask", text, confirm_id))

    def stop_speaking(self):
        """Мгновенно замолчать: обрывает фразу, отменяет несказанное и не ждёт продолжения."""
        self.interrupt.set()
        log.info("stop speaking requested")
        self.ui.emit({"type": "state", "state": "sleeping" if self.paused else "idle"})

    def converse(self, text: str, confirm_id=None, follow_up=True, typed=False):
        self.interrupt.clear()
        while text:
            if not typed:
                self.ui.emit({"type": "user", "text": text})
            typed = False
            res = self.ask_core(text, confirm_id)
            confirm_id = None
            if self.interrupt.is_set():
                break
            if res.get("confirm"):
                c = res["confirm"]
                self.ui.emit({"type": "confirm", **c})
                self.ui.keep_open()
                ans = self.listen_phrase(timeout=7) or "нет"
                self.ui.emit({"type": "confirm_done"})
                text, confirm_id = ans, c["id"]
                continue
            if res.get("end"):
                log.info("conversation ended by user phrase")
                break
            if not follow_up or not self.requests.empty():
                break
            # слушаем продолжение разговора, пока не наступит тишина
            secs = max(2.0, config.get_float("HIDE_AFTER_SECONDS"))
            nxt = self.listen_phrase(timeout=secs)
            text = strip_wake(nxt) if nxt else ""
        self.ui.emit({"type": "state", "state": "sleeping" if self.paused else "idle"})
        self.ui.hide_later(1.5)

    def ask_core(self, text: str, confirm_id=None) -> dict:
        """Отправляет текст ядру, показывает ответ потоком и озвучивает по предложениям."""
        self.ui.emit({"type": "state", "state": "thinking"})
        self.ui.emit({"type": "start"})
        speak = config.get_bool("SPEAK_REPLIES")
        futures, buf, full, meta, confirm = [], "", [], "", None
        mood = None
        in_code, fence_tail = False, ""   # внутри блока кода ```…``` (не озвучивается)
        fixed_text = None
        ended = False
        said_status = False
        player = None
        if speak:
            player = _Player(self)
        try:
            with httpx.Client(timeout=httpx.Timeout(180, connect=5)) as c:
                with c.stream("POST", f"http://127.0.0.1:{self.port}/chat",
                              headers={"Authorization": "Bearer " + config.token()},
                              json={"text": text, "confirm_id": confirm_id, "source": "voice"}) as r:
                    for line in r.iter_lines():
                        if self.interrupt.is_set():
                            break  # велели замолчать — дальше не читаем
                        if not line.strip():
                            continue
                        ev = json.loads(line)
                        if ev["type"] == "meta":
                            if ev.get("brain") == "claude":
                                meta = "Claude"
                            elif ev.get("brain") == "wiki":
                                meta = "Википедия: " + ", ".join(x["title"] for x in ev.get("sources", [])[:2])
                            elif ev.get("brain") == "agent":
                                meta = "агент: папка ULTRON"
                            elif ev.get("brain") == "vision":
                                meta = "зрение: " + (ev.get("model") or "")
                            elif ev.get("brain") == "docs":
                                meta = "документация: " + ", ".join(x["site"] for x in ev.get("sources", [])[:2])
                            elif ev.get("brain") == "web":
                                meta = "интернет: " + ", ".join(x["site"] for x in ev.get("sources", [])[:3])
                            else:
                                meta = ev.get("model") or ""
                        elif ev["type"] == "emotion":
                            if player and buf.strip():
                                # фраза до смены настроения звучит ещё со старой интонацией
                                ready, buf = speech.split_sentences(buf)
                                for s_ in ready:
                                    player.add(s_, mood)
                            mood = ev.get("emotion")
                            self.ui.emit({"type": "emotion", "emotion": mood})
                        elif ev["type"] == "persona":
                            self.ui.emit(ev)
                        elif ev["type"] == "files":
                            # найденные файлы — окно не прячем, чтобы список можно было рассмотреть
                            self.ui.show(auto_hide=False)
                            self.ui.emit(ev)
                        elif ev["type"] == "step":
                            # шаг агента («📝 создан main.py») — показываем в чате, но не зачитываем
                            full.append(ev["text"])
                            self.ui.emit({"type": "delta", "text": ev["text"]})
                        elif ev["type"] == "status":
                            self.ui.emit({"type": "status", "text": ev["text"]})
                            if player and not said_status:
                                said_status = True
                                player.add(ev["text"])  # «Секунду, ищу в интернете» — чтобы не было тишины
                        elif ev["type"] == "done" and ev.get("end"):
                            ended = True                     # «всё, спасибо» / «хватит» — разговор окончен
                        elif ev["type"] == "done" and ev.get("fixed"):
                            fixed_text = ev.get("text")      # код в ответе исправлен — покажем исправленный
                        elif ev["type"] == "confirm":
                            confirm = {"id": ev["id"], "question": ev["question"]}
                        elif ev["type"] == "delta":
                            full.append(ev["text"])
                            self.ui.emit({"type": "delta", "text": ev["text"]})
                            if player:
                                # блоки кода ```…``` показываем в чате, но не зачитываем
                                for k, part in enumerate(re.split(r"(```)", fence_tail + ev["text"])):
                                    if part == "```":
                                        in_code = not in_code
                                        if in_code:   # перед кодом договариваем начатую фразу
                                            if buf.strip():
                                                player.add(buf.strip(), mood)
                                            buf = ""
                                    elif not in_code:
                                        buf += part
                                fence_tail = ""
                                if buf.endswith("`"):   # кавычки блока могли прийти разрезанными
                                    fence_tail = buf[len(buf.rstrip("`")):]
                                    buf = buf[:len(buf) - len(fence_tail)]
                                ready, buf = speech.split_sentences(buf)
                                for s in ready:
                                    player.add(s, mood)
        except Exception as e:
            log.exception("core request failed")
            msg = f"Ядро не отвечает: {e}"
            full.append(msg)
            self.ui.emit({"type": "delta", "text": msg})
        if player and buf.strip() and not self.interrupt.is_set():
            player.add(buf.strip(), mood)
        self.ui.emit({"type": "done", "meta": meta, **({"replace": fixed_text} if fixed_text else {})})
        if player:
            player.finish()
        return {"text": "".join(full), "confirm": confirm, "end": ended}

    def say(self, text: str, mood=None):
        """Просто озвучить фразу (напоминания)."""
        self.interrupt.clear()
        p = _Player(self)
        p.add(text, mood)
        p.finish()

    # ------------------------------------------------------------ звук
    def beep(self):
        try:
            import sounddevice as sd
            sr = 24000
            t = np.linspace(0, 0.16, int(sr * 0.16), False)
            f = np.where(t < 0.07, 740, 1110)
            env = np.minimum(1, t / 0.01) * np.exp(-t * 14)
            tone = (0.22 * np.sin(2 * np.pi * f * t) * env).astype(np.float32)
            sd.play(tone, sr)
            sd.wait()
        except Exception as e:
            log.debug("beep failed: %s", e)

    def chime(self, on: bool):
        """Короткий звук: вверх — слушаю, вниз — не слушаю."""
        try:
            import sounddevice as sd
            sr = 24000
            t = np.linspace(0, 0.22, int(sr * 0.22), False)
            f = np.where(t < 0.1, 660, 990) if on else np.where(t < 0.1, 880, 520)
            env = np.minimum(1, t / 0.01) * np.exp(-t * 10)
            sd.play((0.2 * np.sin(2 * np.pi * f * t) * env).astype(np.float32), sr)
            sd.wait()
        except Exception as e:
            log.debug("chime failed: %s", e)

    def play(self, pcm: np.ndarray, sr: int):
        import sounddevice as sd
        with self.speak_lock:
            self.speaking = True
            self.ui.emit({"type": "state", "state": "speaking"})
            try:
                with sd.OutputStream(samplerate=sr, channels=1, dtype="float32") as out:
                    step = int(sr * 0.05)
                    for i in range(0, len(pcm), step):
                        if self.interrupt.is_set():
                            break
                        chunk = pcm[i:i + step]
                        out.write(chunk.reshape(-1, 1))
                        self.ui.level(min(1.0, rms(chunk) * 9))
            except Exception as e:
                log.warning("playback failed: %s", e)
            finally:
                self.ui.level(0)
                time.sleep(0.15)
                self.flush()
                self.speaking = False


class _Player:
    """Синтезирует предложения параллельно и проигрывает строго по порядку."""

    def __init__(self, engine: VoiceEngine):
        self.e = engine
        self.q: queue.Queue = queue.Queue()
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()
        self.count = 0
        self.cut = False
        try:
            self.limit = int(config.get("SPEAK_MAX_SENTENCES") or 0)
        except ValueError:
            self.limit = 6

    def add(self, sentence: str, mood=None):
        # длинный ответ голосом не зачитываем целиком: начало вслух, остальное — на экране
        if self.limit and self.count >= self.limit:
            if not self.cut:
                self.cut = True
                self._enqueue("Остальное — на экране.", "calm")
            return
        self.count += 1
        self._enqueue(sentence, mood)

    def _enqueue(self, sentence: str, mood=None):
        fut = self.e.tts_pool.submit(self._synth, sentence, mood)
        fut.sentence = sentence          # что именно звучит — чтобы перебивание не сработало на собственные слова
        self.q.put(fut)

    @staticmethod
    def _synth(sentence: str, mood=None):
        data, mime = asyncio.run(speech.synth(sentence, mood=mood))
        return speech.decode_to_pcm(data, mime) if data else None

    def _run(self):
        while True:
            fut = self.q.get()
            if fut is None:
                return
            if self.e.interrupt.is_set():
                fut.cancel()
                continue
            self.e.now_saying = getattr(fut, "sentence", "")
            try:
                res = fut.result(timeout=30)
                if res is not None and not self.e.interrupt.is_set():
                    self.e.play(*res)
            except Exception as e:
                log.warning("tts failed: %s", e)

    def finish(self):
        self.q.put(None)
        self.t.join(timeout=120)

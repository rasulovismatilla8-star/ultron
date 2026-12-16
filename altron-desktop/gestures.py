"""Камера и управление жестами (MediaPipe Hands).

Камера включается ТОЛЬКО по просьбе: кнопка «Камера» на панели, фраза «включи режим жестов».
Выключение сразу освобождает камеру. Кадры никуда не отправляются и не сохраняются на диск;
для превью в панели хранится только последний кадр в памяти.

Нужны библиотеки: mediapipe (1.x, с ним ставится opencv-contrib-python) и файл модели
models/mediapipe/hand_landmarker.task. Без них модуль честно сообщает статус "missing".

Жесты (простой набор, 2026-12):
  ☝ указательный палец      → курсор (ведёт ОСНОВАНИЕ пальца — при нажатии курсор не дёргается);
  👆 тычок пальцем          → нажатие: кончик быстро подался вперёд к камере ИЛИ палец быстро «клюнул» вниз
                              и вернулся — как будто нажимаешь кнопку в воздухе;
  👆👆 два тычка подряд      → двойное нажатие (открыть);
  👆 тычок и задержать 1 с  → правая кнопка (в режиме мыши);
  👋 ладонью махнуть влево/вправо → листать;
  ✋ открытая ладонь 1 с     → назад (и Ультрон замолкает);
  ✊ кулак 1 с               → выйти из режима камеры.
"""
import base64
import logging
import math
import threading
import time

import config
from collections import deque

log = logging.getLogger("altron.gestures")

WRIST, THUMB_TIP, THUMB_IP, INDEX_MCP, INDEX_PIP, INDEX_TIP = 0, 4, 3, 5, 6, 8
FINGERS = [(8, 6, 5), (12, 10, 9), (16, 14, 13), (20, 18, 17)]   # (кончик, сустав, основание): указ., средний, безым., мизинец


def model_path():
    from pathlib import Path
    return Path(__file__).resolve().parent.parent / "models" / "mediapipe" / "hand_landmarker.task"


def available() -> tuple[bool, str]:
    try:
        import cv2  # noqa: F401
        from mediapipe.tasks.python.vision import hand_landmarker  # noqa: F401
    except Exception as e:
        return False, f"не установлены библиотеки: {getattr(e, 'name', None) or e}"
    if not model_path().exists():
        return False, "нет файла модели руки models/mediapipe/hand_landmarker.task"
    return True, ""


def _d(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def fingers_up(lm) -> list:
    """Какие из 4 пальцев (без большого) вытянуты: кончик дальше от запястья, чем средний сустав."""
    w = lm[WRIST]
    return [_d(lm[tip], w) > _d(lm[pip], w) * 1.12 for tip, pip, _ in FINGERS]


def classify(lm) -> str | None:
    """21 точка руки (x, y в долях кадра) → point | pinch | palm | fist | three | None."""
    if not lm or len(lm) < 21:
        return None
    size = _d(lm[WRIST], lm[9]) or 1e-6              # масштаб руки: запястье → основание среднего пальца
    up = fingers_up(lm)
    pinch = _d(lm[THUMB_TIP], lm[INDEX_TIP]) / size < 0.32
    if pinch and not all(up[1:]):
        return "pinch"
    if all(up):
        return "palm"
    if up[0] and up[1] and up[2] and not up[3]:
        return "three"                                 # указательный, средний, безымянный — «три пальца»
    if up[0] and up[1] and not up[2] and not up[3]:
        return "two"                                   # указательный + средний — прокрутка
    if up[0] and not any(up[1:]):
        return "point"
    if not any(up):
        return "fist"
    return None


class _OneEuro:
    """Курсор стоит спокойно, когда рука почти не движется, и не отстаёт при быстром движении."""

    # min_cutoff 3 Гц — палец в покое не дрожит; beta 8 — при движении фильтр почти сразу «открывается»
    # (было 1.6/0.6: при обычной скорости руки курсор отставал на 70–100 мс — ощущалось как лаг)
    def __init__(self, min_cutoff=3.0, beta=8.0):
        self.min_cutoff, self.beta = min_cutoff, beta
        self.x = self.dx = self.t = None

    def __call__(self, x, t):
        if x is None:
            self.x = None
            return None
        if self.x is None or t - self.t > 0.5:
            self.x, self.dx, self.t = x, 0.0, t
            return x
        dt = max(1e-3, t - self.t)
        a_d = 1 / (1 + 1 / (2 * math.pi * 1.0 * dt))
        self.dx += a_d * ((x - self.x) / dt - self.dx)
        cutoff = self.min_cutoff + self.beta * abs(self.dx)
        a = 1 / (1 + 1 / (2 * math.pi * cutoff * dt))
        self.x += a * (x - self.x)
        self.t = t
        return self.x


class GestureTracker:
    """Простые события поверх покадровой классификации.

    tap / double_tap / tap_hold — нажатие тычком; swipe_left / swipe_right — взмах ладонью;
    back — открытая ладонь держится 1 с; exit — кулак 1 с.
    Тычок ловится двумя способами (что сработает раньше):
      push  — кончик указательного подался к камере относительно основания пальца (глубина z от MediaPipe);
      flick — кончик быстро опустился относительно основания и вернулся (палец «клюнул»).
    sensitivity 0..1 — пороги тычка (0,5 — по умолчанию).
    """

    def __init__(self, hold_sec: float = 1.0, sensitivity: float = 0.5):
        self.hold_sec = hold_sec
        self.set_sensitivity(sensitivity)
        self.hist = deque(maxlen=20)       # (t, x центра ладони, y центра, жест)
        self.fhist = deque(maxlen=20)      # (t, push, flick, x основания, y основания) — для тычка
        self.last_event = {}
        self.palm_since = None
        self.fist_since = None
        self.tap_down = None               # момент нажатия (палец ещё «внутри»)
        self.hold_fired = False
        self.last_tap = -10.0
        self.last_point = -10.0
        self.debug = deque(maxlen=10)
        self.fx, self.fy = _OneEuro(), _OneEuro()      # сглаженный курсор для панели

    def set_sensitivity(self, s: float):
        s = max(0.0, min(1.0, float(s)))
        # подобрано по журналу 04.12: «клевок» пальцем у владельца — 0,20…0,90, подача к камере (z) почти не видна
        self.push_thr = 0.30 - 0.16 * s    # насколько кончик подался к камере (в долях размера руки)
        self.flick_thr = 0.24 - 0.14 * s   # насколько кончик «клюнул» вниз: 0,5 → 0,17
        self.move_tol = 0.18 + 0.14 * s    # насколько может сдвинуться основание пальца при нажатии (доля кадра)

    def _cool(self, name: str, sec: float, t: float) -> bool:
        if t - self.last_event.get(name, -1e9) < sec:
            return False
        self.last_event[name] = t
        return True

    def _finger(self, lm):
        """push: кончик ближе к камере, чем основание; flick: кончик ниже, чем обычно — обе в долях размера руки."""
        size = _d(lm[WRIST], lm[9]) or 1e-6
        z_tip = lm[INDEX_TIP][2] if len(lm[INDEX_TIP]) > 2 else 0.0
        z_mcp = lm[INDEX_MCP][2] if len(lm[INDEX_MCP]) > 2 else 0.0
        push = (z_mcp - z_tip) / size
        flick = (lm[INDEX_TIP][1] - lm[INDEX_MCP][1]) / size
        return push, flick

    def update(self, lm, t: float | None = None) -> dict:
        """{"gesture", "x", "y", "event", "hold", "press"}: x/y — курсор (основание указательного), 0..1, зеркально."""
        t = t if t is not None else time.time()
        if lm is None:
            event = None
            # рука пропала: если перед этим она быстро летела вбок — это взмах (при взмахе руку часто «теряет»)
            seen = [h for h in self.hist if t - h[0] <= 0.5]
            if len(seen) >= 3 and t - seen[-1][0] < 0.25:
                dx = seen[-1][1] - seen[0][1]
                dy = seen[-1][2] - seen[0][2]
                if abs(dx) > 0.14 and abs(dx) > abs(dy) * 1.2 and self._cool("swipe", 0.8, t):
                    event = "swipe_right" if dx < 0 else "swipe_left"
                    self.hist.clear()
            if self.hist and t - self.hist[-1][0] > 0.4:      # долго нет руки — тогда уже забываем
                self.hist.clear()
                self.fhist.clear()
            self.palm_since = self.fist_since = self.tap_down = None
            return {"gesture": None, "x": None, "y": None, "event": event, "hold": 0, "press": 0}
        g = classify(lm)
        cx = (lm[0][0] + lm[9][0]) / 2
        cy = (lm[0][1] + lm[9][1]) / 2
        self.hist.append((t, cx, cy, g))
        event = None
        # ---- взмах ладонью: за 0,4 с центр ушёл больше чем на 22% ширины кадра (картинка зеркальная)
        old = [h for h in self.hist if t - h[0] <= 0.5]
        moving_hand = [h for h in old if h[3] not in ("point", "pinch", "two")]
        if len(old) >= 3 and len(moving_hand) >= len(old) * 0.6 and g not in ("point", "pinch", "two"):
            dx = old[-1][1] - old[0][1]
            dy = old[-1][2] - old[0][2]
            if abs(dx) > 0.18 and abs(dx) > abs(dy) * 1.2 and self._cool("swipe", 0.8, t):
                event = "swipe_right" if dx < 0 else "swipe_left"
                self.hist.clear()
        # ---- ладонь неподвижно 1 с — «назад»
        if g == "palm" and not event:
            self.palm_since = self.palm_since if self.palm_since is not None else t
            recent = [h for h in self.hist if t - h[0] <= 1.0]
            still = recent and max(h[1] for h in recent) - min(h[1] for h in recent) < 0.06
            if t - self.palm_since >= 1.0 and still and self._cool("back", 2.0, t):
                event = "back"
        else:
            self.palm_since = None
        # ---- кулак 1 с — «выход»
        if g == "fist" and not event:
            self.fist_since = self.fist_since if self.fist_since is not None else t
            if t - self.fist_since >= 1.0 and self._cool("exit", 2.0, t):
                event = "exit"
        else:
            self.fist_since = None
        # ---- тычок
        push, flick = self._finger(lm)
        mx, my = 1 - lm[INDEX_MCP][0], lm[INDEX_MCP][1]
        # при тычке к камере палец на картинке «укорачивается» и может на миг выглядеть кулаком —
        # поэтому полсекунды после указательного пальца тычок продолжаем отслеживать
        if g in ("point", "pinch"):
            self.last_point = t
        pointing = g in ("point", "pinch") or (g != "palm" and t - self.last_point < 0.5)
        press = 0.0
        if pointing:
            base = [f for f in self.fhist if 0.25 <= t - f[0] <= 0.7]        # как палец стоял чуть раньше
            if self.tap_down is not None:
                base = [self.tap_base]                                        # пока нажато — сравниваем с моментом нажатия
            if base:
                p0 = min(f[1] for f in base)
                f0 = min(f[2] for f in base)
                dp, df = push - p0, flick - f0
                press = max(dp / self.push_thr, df / self.flick_thr, 0.0)
                # нажатие — это БЫСТРОЕ движение: большая часть изменения — за последние 0,25 с.
                # Медленно наклонил палец (или устала рука) — не нажатие.
                if self.tap_down is None:
                    near = [f for f in self.fhist if 0.15 <= t - f[0] <= 0.3]
                    if near:
                        quick = max((push - near[-1][1]) / self.push_thr, (flick - near[-1][2]) / self.flick_thr)
                        if quick < 0.6:
                            press = min(press, 0.9)
                moved = abs(mx - base[-1][3]) + abs(my - base[-1][4])           # основание почти на месте
                if self.tap_down is None and press >= 1.0 and moved < self.move_tol and not event:
                    self.tap_down, self.hold_fired = t, False
                    self.tap_base = (t, p0, f0, base[-1][3], base[-1][4])
                    if t - self.last_tap <= 0.6:
                        event = "double_tap"
                        self.last_tap = -10.0
                    else:
                        event = "tap"
                        self.last_tap = t
                    self.debug.append(f"tap push={dp:.2f} flick={df:.2f}")
                elif self.tap_down is not None:
                    if press < 0.45:                                          # палец вернулся
                        self.tap_down = None
                    elif t - self.tap_down >= self.hold_sec and not self.hold_fired and not event:
                        self.hold_fired = True
                        event = "tap_hold"
                elif press >= 0.6:
                    self.debug.append(f"почти тычок: push={dp:.2f} flick={df:.2f} сдвиг={moved:.2f}")
            if self.tap_down is None:
                self.fhist.append((t, push, flick, mx, my))
        else:
            self.tap_down = None
            self.fhist.clear()
        # ---- два пальца вверх/вниз — прокрутка (как на сенсорном экране)
        scroll = 0.0
        if g == "two":
            prev = [h for h in self.hist if h[3] == "two" and 0 < t - h[0] <= 0.2]
            if prev:
                scroll = (prev[-1][2] - cy) * 12          # рука вверх → листаем вверх (как пальцем по экрану)
        sx, sy = self.fx(mx, t), self.fy(my, t)
        return {"gesture": g, "x": mx, "y": my, "sx": round(sx, 4), "sy": round(sy, 4), "event": event,
                "press": round(min(press, 1.0), 2), "scroll": round(scroll, 3),
                "hold": round(min(1.0, (t - self.tap_down) / self.hold_sec), 2) if self.tap_down else 0,
                "lm": [(round(1 - q[0], 3), round(q[1], 3)) for q in lm]}


class Camera:
    """Поток камеры: 640×360, ~15 кадров/с, одна рука. Включается/выключается явно."""

    def __init__(self, on_event, on_status):
        self.on_event, self.on_status = on_event, on_status
        self.running = False
        self.thread = None
        self.state = "off"                 # off | starting | on | tracking | missing | error
        self.error = ""
        self.frame_jpg = None
        self.fps = 0.0
        self.fps_target = 30               # камера даёт 30 к/с; свёрнутая — 15
        self.frame_seq = 0                 # номер кадра для потока MJPEG
        self.enhance = True                # автоосветление тёмного кадра (CLAHE)
        self.preview_size = (320, 180)     # полноэкранная сцена — 640×360
        self.preview_every = 0.2           # полноэкранная сцена — 12 кадров/с
        self.draw_points = True            # на маленьком превью точки рисуем здесь, на большом — сама панель
        self.hold_sec = 1.0                # тычок и задержать столько секунд — правая кнопка
        self.tap_sensitivity = 0.5         # чувствительность тычка (настройка GESTURE_TAP_SENSITIVITY)

    def status(self) -> dict:
        ok, why = available()
        return {"state": self.state if ok or self.state != "off" else "missing" if not ok else "off",
                "error": self.error or (why if not ok else ""), "fps": round(self.fps, 1), "available": ok}

    def start(self) -> dict:
        ok, why = available()
        if not ok:
            self.state, self.error = "missing", why
            self.on_status(self.status())
            return self.status()
        if self.running:
            return self.status()
        self.running, self.error = True, ""
        self.state = "starting"
        self.on_status(self.status())
        self.thread = threading.Thread(target=self._loop, name="camera", daemon=True)
        self.thread.start()
        return self.status()

    def stop(self) -> dict:
        self.running = False
        if self.thread:
            self.thread.join(timeout=3)
        self.thread, self.frame_jpg = None, None
        self.state = "off"
        self.on_status(self.status())
        return self.status()

    def preview_b64(self) -> str | None:
        return base64.b64encode(self.frame_jpg).decode("ascii") if self.frame_jpg else None

    def _open(self, cv2):
        """Media Foundation — 30 кадров/с с автоэкспозицией (проверено: так жесты отзывчивее всего); запасной — DirectShow."""
        for backend in (cv2.CAP_MSMF, cv2.CAP_DSHOW):
            try:
                idx = int(config.get("CAMERA_INDEX") or 0)   # 0 — встроенная; 1, 2 — USB-камера или телефон
            except ValueError:
                idx = 0
            cap = cv2.VideoCapture(idx, backend)
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                ok, frame = cap.read()
                if ok:
                    log.info("camera opened via %s", "MSMF" if backend == cv2.CAP_MSMF else "DSHOW")
                    if config.get_bool("CAMERA_NIGHT"):    # ночной режим: светлее, но в темноте ≤16 кадров/с — по умолчанию выкл.
                        self._night(cap, cv2, frame)
                    return cap
            cap.release()
        raise RuntimeError("камера не открылась (занята другой программой или её нет)")

    def _night(self, cap, cv2, frame):
        """Ночной режим: в тёмной комнате камера сама держит слишком короткую выдержку — кадр почти чёрный.
        Чуть длиннее выдержка (-4 ≈ 1/16 с, ещё 30 кадров/с) + аппаратное усиление: свет собирает сама камера,
        поэтому шума меньше, чем от программного осветления. При выключении всё возвращается как было."""
        self._night_on = False
        t = time.time()
        while time.time() - t < 0.6:                     # автоэкспозиция успевает подстроиться
            ok, f = cap.read()
            if ok:
                frame = f
        bright = float(frame[::8, ::8].mean())
        if bright >= 55:
            return
        try:
            self._night_prev = (cap.get(cv2.CAP_PROP_AUTO_EXPOSURE), cap.get(cv2.CAP_PROP_EXPOSURE),
                                cap.get(cv2.CAP_PROP_GAIN))
            cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)    # ручная выдержка
            cap.set(cv2.CAP_PROP_EXPOSURE, -4)
            cap.set(cv2.CAP_PROP_GAIN, 128 if bright < 30 else 70)
            self._night_on = True
            ok, f = cap.read()
            log.info("camera night mode: brightness %.0f -> %.0f", bright, float(f[::8, ::8].mean()) if ok else -1)
        except Exception as e:
            log.info("camera night mode unavailable: %s", e)

    def _night_off(self, cap, cv2):
        if not getattr(self, "_night_on", False):
            return
        try:
            auto, exp, gain = self._night_prev
            cap.set(cv2.CAP_PROP_GAIN, gain)
            cap.set(cv2.CAP_PROP_EXPOSURE, exp)
            cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.75)   # снова автоэкспозиция — для Zoom и других программ
        except Exception:
            pass
        self._night_on = False

    def _grab(self, cap):
        """Отдельный поток: читает камеру без остановки и держит только ПОСЛЕДНИЙ кадр (никакой очереди — никакой задержки)."""
        while self.running:
            ok, frame = cap.read()
            if ok:
                with self._fcond:
                    self._frame, self._fseq = frame, self._fseq + 1
                    self._fcond.notify_all()
            else:
                time.sleep(0.01)

    def _loop(self):
        import cv2
        import mediapipe as mp
        import numpy as np
        from mediapipe.tasks.python.core.base_options import BaseOptions
        from mediapipe.tasks.python.vision import hand_landmarker as hl
        from mediapipe.tasks.python.vision.core.vision_task_running_mode import VisionTaskRunningMode
        cap = None
        det = None
        self._fcond = threading.Condition()
        self._frame, self._fseq = None, 0
        try:
            cap = self._open(cv2)
            grabber = threading.Thread(target=self._grab, args=(cap,), name="camera-grab", daemon=True)
            grabber.start()
            det = hl.HandLandmarker.create_from_options(hl.HandLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(model_path())),
                running_mode=VisionTaskRunningMode.VIDEO, num_hands=1,
                min_hand_detection_confidence=0.55, min_hand_presence_confidence=0.5, min_tracking_confidence=0.5))
            t_start = time.time()
            tracker = GestureTracker(hold_sec=self.hold_sec, sensitivity=self.tap_sensitivity)
            self.state = "on"
            self.on_status(self.status())
            n, t0, last_jpg, seen, last_proc = 0, time.time(), 0.0, 0, 0.0
            gamma_lut, gamma_lut_g, gamma_now = None, 1.0, 0.8
            clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
            while self.running:
                with self._fcond:
                    if self._fseq == seen:
                        self._fcond.wait(0.2)
                    if self._fseq == seen or self._frame is None:
                        continue
                    frame, seen = self._frame, self._fseq
                now = time.time()
                if now - last_proc < 1 / max(5, self.fps_target) - 0.004:   # свёрнутая камера — реже, экономим процессор
                    continue
                last_proc = now
                tracker.hold_sec = self.hold_sec
                tracker.set_sensitivity(self.tap_sensitivity)
                small = cv2.resize(frame, (640, 360)) if frame.shape[1] != 640 or frame.shape[0] != 360 else frame
                # автоосветление: в тёмной комнате и тебя на экране, и руку для распознавания видно хуже.
                # Гамма плавно подстраивается к средней яркости ~120 (без мигания), а CLAHE вытягивает
                # детали в тенях, не пересвечивая лицо и окно. Всё — таблицами, ~3 мс на кадр.
                bright = float(small[::8, ::8].mean())
                want_g = min(1.0, max(0.38, np.log(128 / 255) / np.log(max(bright, 6.0) / 255)))
                gamma_now += (want_g - gamma_now) * 0.08
                det_img = small
                if gamma_now < 0.97:
                    if gamma_lut is None or abs(gamma_lut_g - gamma_now) > 0.015:
                        gamma_lut_g = gamma_now
                        gamma_lut = np.array([((i / 255.0) ** gamma_now) * 255 for i in range(256)], dtype=np.uint8)
                    det_img = cv2.LUT(small, gamma_lut)
                if bright < 110 and self.enhance and config.get_bool("CAMERA_NIGHT"):
                    lab = cv2.cvtColor(det_img, cv2.COLOR_BGR2LAB)
                    lab[:, :, 0] = clahe.apply(lab[:, :, 0])
                    det_img = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
                rgb = cv2.cvtColor(det_img, cv2.COLOR_BGR2RGB)
                res = det.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb),
                                           int((now - t_start) * 1000))
                lm = [(q.x, q.y, q.z) for q in res.hand_landmarks[0]] if res.hand_landmarks else None
                st = "tracking" if lm else "on"
                if st != self.state:
                    self.state = st
                    self.on_status(self.status())
                ev = tracker.update(lm, t=now)
                while tracker.debug:
                    log.info("gesture: %s", tracker.debug.popleft())   # для подстройки порогов по журналу
                self.on_event(ev)
                if now - last_jpg > self.preview_every:        # картинка для панели (поток MJPEG и маленькое превью)
                    last_jpg = now
                    pw, ph = self.preview_size
                    view = cv2.flip(det_img, 1)
                    view = cv2.resize(view, (pw, ph)) if (pw, ph) != (640, 360) else view
                    if lm and self.draw_points:
                        for x, y, *_ in lm:
                            cv2.circle(view, (int((1 - x) * pw), int(y * ph)), 2, (255, 220, 60), -1)
                    self.frame_jpg = cv2.imencode(".jpg", view, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()
                    self.frame_seq += 1
                n += 1
                if now - t0 >= 2:
                    self.fps, n, t0 = n / (now - t0), 0, now
                    if now - getattr(self, "_perf_log", 0) > 10:   # для разбора «лагает»: скорость, яркость, задержка
                        self._perf_log = now
                        log.info("camera perf: %.1f fps, brightness %.0f, processing %.0f ms/frame",
                                 self.fps, bright, (time.time() - now) * 1000)
            det.close()
            det = None
        except Exception as e:
            log.exception("camera failed")
            self.error = str(e)
            self.state = "error"
            self.running = False
        finally:
            self.running = False
            if det is not None:
                det.close()
            if cap is not None:
                try:
                    time.sleep(0.1)                      # поток чтения успевает остановиться
                    self._night_off(cap, cv2)
                    cap.release()                        # камера освобождена — индикатор Windows гаснет
                except Exception as e:                   # при выходе из программы OpenCV иногда падает здесь
                    log.warning("camera release: %s", e)
            if self.state != "error":
                self.state = "off"
            self.frame_jpg = None
            self.on_status(self.status())

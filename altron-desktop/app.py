"""ULTRON для Windows: ядро + окно + трей + голос в одном процессе.

Запуск без консоли:  venv\\Scripts\\pythonw.exe altron-desktop\\app.py
Ключи:  --show  (сразу показать окно)   --no-voice  (без микрофона)
"""
import base64
import collections
import ctypes
import io
import json
import logging
import os
import queue
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "altron-core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402

# без консоли (pythonw) print() падает — перенаправляем вывод в лог
if sys.stdout is None or sys.stderr is None or not hasattr(sys.stdout, "write"):
    _logf = open(config.LOGS / "stdout.log", "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = _logf

import server  # noqa: E402  (настраивает логирование)

log = logging.getLogger("altron.desktop")
PORT = int(config.get("ALTRON_PORT"))
ICON = ROOT / "assets" / "icon.png"
WIN_W, WIN_H = 380, 300   # маленькое окошко в углу (логические пиксели)
ICON_ICO = ROOT / "assets" / "icon.ico"


# ------------------------------------------------------------------ один экземпляр

def already_running() -> bool:
    """Если ALTRON уже запущен — просим его показать окно и выходим."""
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW(None, False, "Local\\ALTRON_single_instance")
    if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        import httpx
        for _ in range(6):
            try:
                r = httpx.post(f"http://127.0.0.1:{PORT}/ui/show",
                               headers={"Authorization": "Bearer " + config.token()}, timeout=3)
                if r.status_code == 200:
                    return True
            except Exception:
                pass
            time.sleep(1)
        # «старый» экземпляр не отвечает (завершается или завис) — запускаемся сами
        logging.getLogger("altron.desktop").warning("stale instance detected, starting anyway")
    return False


def kill_orphan_webviews(storage: Path):
    """Если прошлый запуск ALTRON был аварийно убит, его процессы WebView2 могут держать
    папку данных окна — тогда новое окно не откроется. Закрываем только «свои» процессы."""
    try:
        import psutil
        key = str(storage).lower()
        for p in psutil.process_iter(["name", "cmdline"]):
            if (p.info["name"] or "").lower() == "msedgewebview2.exe" and \
                    key in " ".join(p.info["cmdline"] or []).lower():
                p.kill()
    except Exception as e:
        logging.getLogger("altron.desktop").debug("orphan cleanup: %s", e)


def lan_ips() -> list:
    ips = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith(("127.", "169.254.")) and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        if ip in ips:
            ips.remove(ip)
        ips.insert(0, ip)
    except Exception:
        pass
    return [i for i in ips if not i.startswith("100.")] + [i for i in ips if i.startswith("100.")]


# ------------------------------------------------------------------ интерфейс

class UI:
    """Мост Python ↔ окно, который НИКОГДА не блокирует голос.

    - События (текст ответа, состояние ядра) кладутся в очередь, а страница сама забирает их
      вызовом pywebview.api.poll() — Python не ждёт окно.
    - Показ/скрытие окна выполняет отдельный поток gui; остальные только ставят задачу.
    """

    def __init__(self):
        self.window = None
        self.visible = False
        self.auto_hide = False
        self.hide_at = 0.0
        # у каждого окна (компактное «compact» и панель «hud») своя очередь событий — оба видят всё
        self.queues = {"compact": collections.deque(maxlen=500), "hud": collections.deque(maxlen=500),
                       "mascot": collections.deque(maxlen=50)}
        self.mascot = None               # окошко робота-помощника (Ctrl+Alt+V)
        self.mascot_visible = False
        self.cond = threading.Condition()
        self._level = {}
        self.hud = None                  # окно панели U.L.T.R.O.N.
        self.hud_visible = False
        self.tray = None
        self.last_poll = 0.0
        self.ops: queue.Queue = queue.Queue()
        threading.Thread(target=self._gui_worker, name="gui", daemon=True).start()
        threading.Thread(target=self._hider, daemon=True).start()

    # ---------- события для страницы
    def emit(self, evt: dict, only: str | None = None):
        with self.cond:
            for name, q in self.queues.items():
                if only and name != only:
                    continue
                if name == "mascot" and evt.get("type") != "mascot":
                    continue
                if evt.get("type") == "level" and not self._shown(name):
                    continue
                q.append(evt)
            self.cond.notify_all()

    def _shown(self, name: str) -> bool:
        if name == "mascot":
            return self.mascot_visible
        return self.hud_visible if name == "hud" else self.visible

    def level(self, v: float):
        if not (self.visible or self.hud_visible):
            return
        with self.cond:
            for name in self.queues:
                if self._shown(name):
                    self._level[name] = round(float(v), 3)
            self.cond.notify_all()

    def poll(self, wait=0.5, client: str = "compact"):
        """Вызывается страницей: отдаёт накопившиеся события этого окна (ждёт до wait секунд)."""
        if client == "compact":
            self.last_poll = time.time()
        q = self.queues[client]
        with self.cond:
            if not q and client not in self._level:
                self.cond.wait(wait)
            out = list(q)
            q.clear()
            lv = self._level.pop(client, None)
            if lv is not None:
                out.append({"type": "level", "v": lv})
        return out

    # ---------- панель U.L.T.R.O.N. (большое окно)
    def show_hud(self, maximize: bool = False):
        if self.hud is None:
            return
        def go():
            try:
                was = self.hud_visible
                self.hud.show()
                self.hud_visible = True
                hwnd = self._hud_hwnd()
                if hwnd and not ctypes.windll.user32.IsWindowVisible(hwnd):
                    ctypes.windll.user32.ShowWindow(hwnd, 5)       # SW_SHOW — если прятали через WinAPI
                if maximize:
                    self.maximize_hud()
                elif not was:
                    self.hud.restore()
                    self.place_hud()
                self.raise_hud()
                if not was:
                    self.emit({"type": "appear"}, only="hud")
            except Exception as e:
                log.warning("show hud failed: %s", e)
        threading.Thread(target=go, daemon=True).start()

    def _hud_hwnd(self):
        import ctypes.wintypes as wt
        u = ctypes.windll.user32
        u.FindWindowW.restype = wt.HWND
        return u.FindWindowW(None, "U.L.T.R.O.N.")

    def maximize_hud(self):
        """На весь экран (рабочая область, панель задач остаётся видна)."""
        hwnd = self._hud_hwnd()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 3)          # SW_MAXIMIZE

    def raise_hud(self):
        """Поднять панель наверх и отдать ей фокус (Windows не любит «кражу» фокуса — короткий Alt помогает)."""
        hwnd = self._hud_hwnd()
        if not hwnd:
            return
        u = ctypes.windll.user32
        u.keybd_event(0x12, 0, 0, 0)
        u.SetForegroundWindow(hwnd)
        u.keybd_event(0x12, 0, 2, 0)

    def place_hud(self, force: bool = False):
        """Окно, созданное скрытым, pywebview оставляет крошечным — ставим размер сами:
        1380×830 (или меньше, если экран меньше), по центру рабочей области, с учётом масштаба Windows."""
        try:
            import ctypes.wintypes as wt
            u = ctypes.windll.user32
            u.FindWindowW.restype = wt.HWND
            u.GetDpiForWindow.argtypes = [wt.HWND]
            u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            hwnd = u.FindWindowW(None, "U.L.T.R.O.N.")
            if not hwnd:
                return
            r = wt.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(r))
            try:
                u.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
                u.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
                aware = u.GetAwarenessFromDpiAwarenessContext(u.GetThreadDpiAwarenessContext())
            except Exception:
                aware = 1
            k = 1.0 if aware == 0 else (u.GetDpiForWindow(hwnd) or 96) / 96
            if not force and r.right - r.left >= 900 * k and r.bottom - r.top >= 600 * k:
                return                                   # размер уже нормальный (или его поменял сам пользователь)
            work = wt.RECT()
            u.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0)
            ww, wh = work.right - work.left, work.bottom - work.top
            w, h = min(int(1380 * k), ww - int(40 * k)), min(int(830 * k), wh - int(40 * k))
            x, y = work.left + (ww - w) // 2, work.top + (wh - h) // 2
            u.SetWindowPos(hwnd, None, x, y, w, h, 0x0004 | 0x4000)   # SWP_NOZORDER | SWP_ASYNCWINDOWPOS
            log.info("hud placed at %s,%s %sx%s", x, y, w, h)
        except Exception as e:
            log.warning("place_hud failed: %s", e)

    def hide_hud(self):
        if self.hud is None:
            return
        self.hud_visible = False
        self.emit({"type": "hidden"}, only="hud")

        def go():
            try:
                self.hud.hide()
            except Exception as e:
                log.warning("hud.hide failed: %s", e)
            time.sleep(0.3)
            hwnd = self._hud_hwnd()
            # развёрнутое через WinAPI окно pywebview иногда «не замечает» — прячем напрямую
            if hwnd and ctypes.windll.user32.IsWindowVisible(hwnd) and not self.hud_visible:
                ctypes.windll.user32.ShowWindow(hwnd, 0)       # SW_HIDE
                log.info("hud hidden via WinAPI")
        threading.Thread(target=go, daemon=True).start()

    # ---------- окно (всё через поток gui)
    def _gui_worker(self):
        while True:
            op, arg = self.ops.get()
            try:
                if op == "show":
                    self._do_show(arg)
                elif op == "hide":
                    self._do_hide()
            except Exception as e:
                log.warning("gui op %s failed: %s", op, e)

    def place(self):
        """Ставит окно в правый нижний угол рабочего стола (в физических пикселях, с учётом масштаба)."""
        try:
            import ctypes.wintypes as wt
            u = ctypes.windll.user32
            u.FindWindowW.restype = wt.HWND
            u.GetDpiForWindow.argtypes = [wt.HWND]
            u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_uint]
            hwnd = u.FindWindowW(None, "ULTRON")
            if not hwnd:
                log.warning("place: window handle not found")
                return
            # если процесс «не знает» про масштаб Windows — координаты уже логические (k = 1)
            try:
                u.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
                u.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
                aware = u.GetAwarenessFromDpiAwarenessContext(u.GetThreadDpiAwarenessContext())
            except Exception:
                aware = 1
            k = 1.0 if aware == 0 else (u.GetDpiForWindow(hwnd) or 96) / 96
            work = wt.RECT()
            u.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0)
            # маленькое окошко в правом верхнем углу
            w = int(WIN_W * k)
            h = min(int(WIN_H * k), (work.bottom - work.top) - int(32 * k))
            x = work.right - w - int(12 * k)
            y = work.top + int(12 * k)
            # SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS: не ждём поток окна (иначе возможна взаимная блокировка)
            ok = u.SetWindowPos(hwnd, wt.HWND(-1), x, y, w, h, 0x0010 | 0x4000)
            log.info("window placed at %s,%s %sx%s ok=%s", x, y, w, h, ok)
            self.placed = bool(ok)
        except Exception as e:
            log.warning("place failed: %s", e)

    @staticmethod
    def ui_mode() -> str:
        """Где идёт разговор: «full» — панель на весь экран, «corner» — маленькое окошко в углу."""
        return "corner" if (config.get("UI_MODE") or "full").lower() == "corner" else "full"

    def any_visible(self) -> bool:
        return self.visible or self.hud_visible

    def show(self, auto_hide=False):
        """Не блокирует: показать окно разговора (по режиму: панель на весь экран или окошко в углу)."""
        try:
            import actions
            actions.remember_foreground()  # «напечатай …» пойдёт в окно, где ты работал
        except Exception:
            pass
        self.auto_hide = auto_hide and (self.auto_hide or not self.any_visible())
        self.hide_at = 0
        if self.hud is not None and self.ui_mode() == "full":
            if self.visible:
                self.ops.put(("hide", None))
            self.show_hud(maximize=True)
            return
        if self.hud_visible:
            self.hide_hud()
        self.ops.put(("show", auto_hide))

    def set_mode(self, mode: str):
        """Кнопки «Во весь экран» / «В угол»: запоминаем режим и сразу переключаем окно."""
        mode = "corner" if mode == "corner" else "full"
        config.update({"UI_MODE": mode})
        self.manual()
        if mode == "full":
            self.ops.put(("hide", None))
            self.show_hud(maximize=True)
        else:
            self.hide_hud()
            self.ops.put(("show", False))
        self.emit({"type": "ui_mode", "mode": mode})

    def _do_show(self, auto_hide):
        if self.window is None:
            return
        if not self.visible:
            self.visible = True
            self.window.show()
            if not getattr(self, "placed", False):
                self.place()
                threading.Timer(0.4, self.place).start()
            self.emit({"type": "appear"}, only="compact")
        else:
            self.place_top()

    def place_top(self):
        """Поднять окно поверх всех (асинхронно, без ожидания потока окна)."""
        try:
            import ctypes.wintypes as wt
            u = ctypes.windll.user32
            u.FindWindowW.restype = wt.HWND
            u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_uint]
            hwnd = u.FindWindowW(None, "ULTRON")
            if hwnd:
                u.SetWindowPos(hwnd, wt.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x4000)
        except Exception:
            pass

    def keep_open(self):
        self.hide_at = 0

    def hide_later(self, delay=1.5):
        if self.auto_hide and self.any_visible():
            self.hide_at = time.time() + delay

    def hide(self):
        self.hide_at = 0
        self.auto_hide = False
        self.ops.put(("hide", None))
        if self.hud_visible:
            self.hide_hud()

    def _do_hide(self):
        if self.window is not None and self.visible:
            self.visible = False
            self.emit({"type": "hidden"}, only="compact")
            self.window.hide()

    def manual(self):
        """Пользователь работает с окном руками — не прятать автоматически."""
        self.auto_hide = False
        self.hide_at = 0

    def _hider(self):
        while True:
            time.sleep(0.3)
            if self.hide_at and time.time() >= self.hide_at:
                self.hide()

    def notify(self, title: str, text: str):
        try:
            if self.tray:
                self.tray.notify(text, title)
        except Exception:
            pass


class Api:
    """Функции, которые окно может вызывать из JavaScript (window.pywebview.api.*)."""

    def __init__(self, app, client: str = "compact"):
        self._app = app
        self._client = client

    def poll(self):
        return self._app.ui.poll(client=self._client)

    def mascot_close(self):
        self._app.mascot_cancel = True
        threading.Timer(0.9, self._app.mascot_hide).start()

    def autopilot_stop(self):
        self._app.autopilot_stop()

    # ---------- панель U.L.T.R.O.N.
    def hud_hide(self):
        self._app.ui.manual()
        self._app.ui.hide_hud()

    def hud_minimize(self):
        try:
            self._app.ui.hud.minimize()
        except Exception:
            pass

    def hud_toggle_fullscreen(self):
        try:
            self._app.ui.hud.toggle_fullscreen()
        except Exception:
            pass

    def compact(self):
        """Кнопка «В угол»: дальше все разговоры — в маленьком окошке в углу."""
        self._app.ui.set_mode("corner")

    def open_hud(self):
        """Кнопка «Во весь экран»: дальше все разговоры — на панели во весь экран."""
        self._app.ui.set_mode("full")

    def ui_mode(self):
        return self._app.ui.ui_mode()

    def touch(self):
        """Пользователь трогает окно мышью/клавиатурой — не прятать его автоматически."""
        self._app.ui.manual()

    def devices(self):
        return self._app.devices()

    def device(self, name, value=None):
        return self._app.device(name, {"on": value})

    def mouse_mode(self, on):
        """Кнопка «Управлять Windows рукой» / «Стоп»."""
        self._app.mouse_mode(bool(on))
        return self._app.devices()

    def hand_key(self, name):
        """Виртуальная кнопка сцены: Пуск, Проводник, Рабочий стол, все окна, рабочие столы."""
        threading.Thread(target=self._app.hand_key, args=(str(name),), daemon=True).start()

    def holo_apps(self):
        import holo
        return holo.apps()

    def holo_windows(self):
        import holo
        return holo.windows_cached()

    def holo_open(self, appid="", hwnd=0):
        threading.Thread(target=self._app.holo_open, args=(str(appid or ""), int(hwnd or 0)), daemon=True).start()
        return True

    def camera_frame(self):
        cam = self._app.camera
        return cam.preview_b64() if cam and config.get_bool("GESTURES_SHOW_PREVIEW") else None

    def info(self):
        open_settings = self._app.open_settings_on_start
        self._app.open_settings_on_start = False
        return {"token": config.token(), "server": f"http://127.0.0.1:{PORT}", "open_settings": open_settings,
                "mic_paused": bool(self._app.voice and self._app.voice.paused), "mic_key": self._app.mic_key()}

    def ask(self, text, confirm_id=None):
        self._app.ui.manual()
        if self._app.voice:
            self._app.voice.ask(text, confirm_id)
        else:
            threading.Thread(target=self._app.text_only, args=(text, confirm_id), daemon=True).start()

    def listen(self):
        self._app.ui.manual()
        if self._app.voice:
            if self._app.voice.paused:
                self._app.voice.set_paused(False)
            self._app.voice.requests.put(("listen",))

    def listen_confirm(self, cid):
        if self._app.voice:
            self._app.voice.requests.put(("confirm", cid))

    def hide(self):
        self._app.ui.hide()

    def stop(self):
        """Кнопка «стоп» в окне / Esc — замолчать."""
        self._app.stop_speaking()

    def mic_pause(self):
        return self._app.toggle_pause()

    def open_data_dir(self):
        os.startfile(str(config.DATA))

    def lan_ips(self):
        return lan_ips()

    def mics(self):
        from voice import VoiceEngine
        v = self._app.voice
        return {"devices": VoiceEngine.input_devices(), "current": getattr(v, "device_name", "") if v else "",
                "error": v.mic_error if v else "голосовой модуль выключен"}

    def qr(self, link):
        import qrcode
        img = qrcode.make(link, box_size=6, border=2)
        b = io.BytesIO()
        img.save(b, format="PNG")
        return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


# ------------------------------------------------------------------ приложение

class App:
    def __init__(self, show=False, voice=True):
        self.ui = UI()
        self.voice = None
        self.want_voice = voice
        self.show_on_start = show
        self.open_settings_on_start = False
        self.server = None
        self.quitting = False
        self.camera = None              # создаётся только когда камеру включили
        self.handmouse = None           # палец — мышь Windows (только по кнопке)
        self.holoapp = None             # окно программы голограммой поверх камеры

    def start_core(self):
        self.server = server.make_server()
        t = threading.Thread(target=self.server.run, name="core", daemon=True)
        t.start()
        import httpx
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{PORT}/status", headers={"Authorization": "Bearer " + config.token()},
                          timeout=2)
                log.info("core is up on port %s", PORT)
                return True
            except Exception:
                time.sleep(0.2)
        log.error("core did not start (port %s busy?)", PORT)
        return False

    def toggle_pause(self, value=None):
        if not self.voice:
            return False
        p = self.voice.set_paused(value)
        if p:
            self.voice.stop_speaking()           # выключили прослушивание — заодно замолкает
        self.ui.emit({"type": "mic", "paused": p, "key": self.mic_key()})
        threading.Thread(target=self.voice.chime, args=(not p,), daemon=True).start()
        self.ui.notify("ULTRON", f"Прослушивание выключено ({self.mic_key()} — включить)" if p
                       else "Прослушивание включено — скажи «Альтрон»")
        if self.ui.tray:
            try:
                self.ui.tray.icon = self.tray_images[1 if p else 0]   # серый значок, пока не слушает
                self.ui.tray.title = f"ULTRON — не слушает ({self.mic_key()})" if p else "ULTRON — скажи «Альтрон»"
            except Exception:
                pass
            self.ui.tray.update_menu()
        return p

    def text_only(self, text, confirm_id):
        """Ответ без голосового модуля (если микрофон отключён ключом --no-voice)."""
        import httpx
        self.ui.emit({"type": "start"})
        with httpx.Client(timeout=180) as c:
            with c.stream("POST", f"http://127.0.0.1:{PORT}/chat", headers={"Authorization": "Bearer " + config.token()},
                          json={"text": text, "confirm_id": confirm_id}) as r:
                for line in r.iter_lines():
                    if line.strip():
                        ev = json.loads(line)
                        if ev["type"] in ("delta", "confirm", "files"):
                            self.ui.emit(ev)
        self.ui.emit({"type": "done"})
        self.ui.emit({"type": "state", "state": "idle"})

    def mic_key(self) -> str:
        return getattr(self, "mic_hotkey", "") or "кнопка в окне"

    def stop_speaking(self):
        if getattr(self, "autopilot_on", False):
            self.autopilot_stop()                           # Ctrl+Alt+S — ещё и стоп автопилота
        if self.voice:
            self.voice.stop_speaking()
        if getattr(self, "handmouse", None) and self.handmouse.active:   # Ctrl+Alt+S — ещё и аварийный выход из режима мыши
            threading.Thread(target=self.mouse_mode, args=(False,), daemon=True).start()

    # ---------------------------------------------------------- устройства (индикаторы на панели)
    def devices(self) -> dict:
        v = self.voice
        cam = self.camera.status() if self.camera else {"state": "off", "available": False}
        return {"mic": {"on": bool(v and v.mic_ok and not v.paused), "paused": bool(v and v.paused),
                        "error": v.mic_error if v else "голосовой модуль выключен",
                        "device": getattr(v, "device_name", "") if v else "", "key": self.mic_key()},
                "camera": {**cam, "allowed": config.get_bool("CAMERA_ALLOWED"),
                           "mouse": bool(self.handmouse and self.handmouse.active)},
                "clap": config.get_bool("CLAP_ENABLED"), "wake": config.get_bool("WAKE_ENABLED"),
                "speaking": bool(v and v.speaking)}

    def device(self, name: str, body: dict) -> dict:
        on = body.get("on")
        if name == "camera":
            if on is None:
                on = not (self.camera and self.camera.running)
            if on and not config.get_bool("CAMERA_ALLOWED"):
                return {**self.devices(), "error": "Камера запрещена в настройках (Разрешения → Камера)."}
            if self.camera is None:
                from gestures import Camera
                self.camera = Camera(self.on_gesture, lambda st: self.ui.emit({"type": "camera", **st}))
            if on:
                self.camera.hold_sec = max(0.6, config.get_float("GESTURE_RIGHT_CLICK_SEC") or 1.0)
                self.camera.tap_sensitivity = config.get_float("GESTURE_TAP_SENSITIVITY") or 0.5
                self._stage_preview()
                self.camera.start()
                self.ui.manual()                           # камера включена — панель с камерой на весь экран
                self.ui.show_hud(maximize=True)
            else:
                self.mouse_mode(False, show=False)
                if self.holoapp and self.holoapp.hwnd:
                    self.holo_leave()
                self.camera.stop()
        elif name == "mic":
            self.toggle_pause(None if on is None else not on)
        elif name == "clap":
            config.update({"CLAP_ENABLED": "1" if (on if on is not None else not config.get_bool("CLAP_ENABLED")) else "0"})
        elif name == "compact":
            self.ui.set_mode("corner")
        elif name == "hud":
            self.ui.set_mode("full")
        elif name == "stop":
            self.stop_speaking()
        elif name == "mouse":
            self.mouse_mode(bool(on) if on is not None else not (self.handmouse and self.handmouse.active))
        elif name == "key":
            self.hand_key(str(body.get("key", "")))
        return self.devices()

    # ---------------------------------------------------------- управление Windows рукой
    HAND_KEYS = {"start": ("win",), "explorer": ("win", "e"), "desktop": ("win", "d"), "taskview": ("win", "tab"),
                 "desk_left": ("ctrl", "win", "left"), "desk_right": ("ctrl", "win", "right"),
                 "next_window": ("alt", "tab"), "prev_window": ("alt", "shift", "tab")}

    def hand_key(self, name: str):
        """Виртуальные кнопки «панели Windows» на камере: Пуск, Проводник, Рабочий стол, все окна…"""
        keys = self.HAND_KEYS.get(name)
        if not keys:
            return
        from handmouse import WinBackend
        if name in ("start", "explorer", "desktop", "taskview", "next_window", "prev_window"):
            self.ui.hide_hud()                             # панель не должна закрывать то, что открываем
            time.sleep(0.35)
        WinBackend().keys(*keys)

    def _stage_preview(self):
        """Большая живая картинка для сцены на весь экран (скелет руки рисует сама панель)."""
        if self.camera:
            self.camera.preview_size, self.camera.preview_every, self.camera.draw_points = (640, 360), 0.03, False
            self.camera.fps_target = 30

    def mouse_mode(self, on: bool, show: bool = True):
        """Палец — мышь Windows. Панель прячется, в углу — маленькая камера с подсказками."""
        if on:
            if not config.get_bool("CAMERA_ALLOWED"):
                return
            if self.camera is None or not self.camera.running:
                self.device("camera", {"on": True})
            if self.handmouse is None:
                from handmouse import HandMouse
                self.handmouse = HandMouse(on_action=self.on_hand_action)
            self.camera.fps_target = 30                    # плавнее курсор
            self.camera.preview_size, self.camera.preview_every, self.camera.draw_points = (320, 180), 0.2, True
            self.handmouse.start()
            self.ui.manual()
            self.ui.hide_hud()
            self.ui.ops.put(("show", False))               # окошко в углу: камера, подсказки, «Стоп»
            self.ui.emit({"type": "mouse", "on": True})
        else:
            was = bool(self.handmouse and self.handmouse.active)
            if self.handmouse:
                self.handmouse.stop()
            self._stage_preview()
            self.ui.emit({"type": "mouse", "on": False})
            if was and show and self.camera and self.camera.running:
                self.ui.ops.put(("hide", None))
                self.ui.show_hud(maximize=True)

    def on_hand_action(self, name: str, label: str):
        if name == "back":            # ладонь — назад к голограммам
            target = self.holo_leave if self.holoapp and self.holoapp.hwnd else self.mouse_mode
            threading.Thread(target=target, args=(False,), daemon=True).start()
        elif name == "exit":          # кулак — выключить камеру
            threading.Thread(target=self.device, args=("camera", {"on": False}), daemon=True).start()
        elif name in ("swipe_left", "swipe_right") and self.holoapp and self.holoapp.hwnd:
            threading.Thread(target=self.holo_cycle, args=(1 if name == "swipe_right" else -1,), daemon=True).start()
        self.ui.emit({"type": "hand_action", "name": name, "label": label})

    # ---------------------------------------------------------- голограммы: приложения и окна в режиме камеры
    def holo_open(self, appid: str = "", hwnd: int = 0):
        """Открыть приложение / окно из голограмм: оно встаёт голограммой поверх камеры, палец — сенсор."""
        import context
        import holo
        if hwnd:
            target = int(hwnd)
        else:
            before = {w["hwnd"] for w in context.windows()}
            if not holo.launch(appid):
                return False
            target = 0
            for _ in range(40):                       # ждём окно нового приложения до 12 с
                time.sleep(0.3)
                new = [w for w in context.windows() if w["hwnd"] not in before and w["title"] not in ("U.L.T.R.O.N.", "ULTRON")]
                if new:
                    target = new[0]["hwnd"]
                    break
            if not target:                            # приложение уже было открыто — Windows просто показала его окно
                act = context.active_window()
                target = act["hwnd"] if act and act["title"] not in ("U.L.T.R.O.N.", "ULTRON") else 0
            if not target:
                self.ui.emit({"type": "toast", "text": "Приложение открылось, но его окно я не нашёл", "ms": 4000})
                return False
            time.sleep(0.6)                           # даём окну дорисоваться
        return self.holo_enter(target)

    def holo_enter(self, hwnd: int) -> bool:
        if self.holoapp is None:
            from holoapp import HoloApp
            self.holoapp = HoloApp()
        res = self.holoapp.enter(hwnd, alpha=int(config.get_float("HOLO_ALPHA") or 215))
        if not res.get("ok"):
            self.ui.emit({"type": "toast", "text": res.get("error", "не получилось"), "ms": 4000})
            return False
        if self.handmouse is None:
            from handmouse import HandMouse
            self.handmouse = HandMouse(on_action=self.on_hand_action)
        if self.camera:
            self.camera.fps_target = 30                 # курсор плавнее
        x, y, w, h = res["rect"]
        self.handmouse.start(region=(x, y, w, h))
        self.ui.manual()
        self.ui.emit({"type": "holoapp", "on": True, **res}, only="hud")
        if res.get("elevated"):
            self.ui.emit({"type": "toast", "ms": 7000, "text": "Это окно запущено от имени администратора — Windows не даёт "
                          "мне делать его прозрачным и нажимать в нём. Открой программу обычным способом."}, only="hud")
        return True

    def holo_leave(self, _=None):
        """Ладонь 1 с: окно возвращается на место, мы — к сетке голограмм."""
        if self.handmouse:
            self.handmouse.stop()
        if self.holoapp:
            self.holoapp.leave()
        if self.camera:
            self._stage_preview()
        self.ui.emit({"type": "holoapp", "on": False}, only="hud")
        self.ui.show_hud(maximize=True)

    def holo_cycle(self, step: int):
        """Взмах в голограмме — следующее / предыдущее открытое окно встаёт голограммой."""
        import holo
        wins = [w for w in holo.windows(limit=12) if w["title"] not in ("U.L.T.R.O.N.", "ULTRON")]
        if len(wins) < 2:
            return
        cur = self.holoapp.hwnd if self.holoapp else None
        idx = next((i for i, w in enumerate(wins) if w["hwnd"] == cur), 0)
        nxt = wins[(idx + step) % len(wins)]["hwnd"]
        self.holo_enter(nxt)

    def on_gesture(self, g: dict):
        """Жест с камеры → мышь Windows (режим мыши) или панель (курсор, кнопки, меню). «Стоп» — замолчать."""
        if self.handmouse and self.handmouse.active:
            act = self.handmouse.feed(g)
            if act or g.get("event"):
                self.ui.emit({"type": "gesture", "gesture": g.get("gesture"), "event": g.get("event"),
                              "action": act, "hold": g.get("hold", 0)}, only="compact")
            if self.holoapp and self.holoapp.hwnd:     # панель под голограммой рисует руку и силу нажатия
                self.ui.emit({"type": "gesture", "holo": True, "action": act, **g}, only="hud")
            return
        if g.get("event") == "back":
            self.stop_speaking()                  # ладонь 1 с — Ультрон замолкает
        if g.get("event") == "exit":              # кулак 1 с — выключить камеру
            threading.Thread(target=self.device, args=("camera", {"on": False}), daemon=True).start()
            return
        if g.get("gesture") or g.get("event"):
            self.ui.emit({"type": "gesture", **g}, only="hud")

    def on_mode(self, ui: dict):
        """Режим включён (голосом или кнопкой): «я пришёл» и хлопки открывают панель."""
        if ui.get("show_hud") and self.ui.ui_mode() == "full":
            self.ui.show_hud(maximize=True)
        self.ui.emit({"type": "mode", **ui})

    def perf(self) -> dict:
        """Для Performance Monitor: потоки приложения, состояние камеры и микрофона."""
        names = sorted({t.name for t in threading.enumerate()})
        return {"threads": len(names), "thread_names": names[:30],
                "camera": self.camera.status() if self.camera else {"state": "off"},
                "tts_cache_mb": round(sum(f.stat().st_size for f in (config.DATA / "tts_cache").glob("*")) / 1024 ** 2, 1)
                if (config.DATA / "tts_cache").exists() else 0}

    def start_hotkey(self):
        """Ctrl+Alt+S в любой программе — ассистент сразу замолкает."""
        def loop():
            import ctypes.wintypes as wt
            u = ctypes.windll.user32
            MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, WM_HOTKEY = 0x1, 0x2, 0x4000, 0x0312
            if not u.RegisterHotKey(None, 1, MOD_ALT | MOD_CONTROL | MOD_NOREPEAT, ord("S")):
                log.warning("hotkey Ctrl+Alt+S is busy (another program uses it)")
            self.mic_hotkey = ""
            self.screen_hotkey = ""
            self.mascot_hotkey = ""
            for letter in "VBY":    # робот-помощник: прилетает и ищет проблему на экране
                if u.RegisterHotKey(None, 4, MOD_ALT | MOD_CONTROL | MOD_NOREPEAT, ord(letter)):
                    self.mascot_hotkey = f"Ctrl+Alt+{letter}"
                    log.info("mascot hotkey: %s", self.mascot_hotkey)
                    break
                log.warning("hotkey Ctrl+Alt+%s is busy (another program uses it)", letter)
            for letter in "EW":     # «глаза»: снимок экрана и вопрос «что тут?» (Ctrl+Alt+E, если свободно)
                if u.RegisterHotKey(None, 3, MOD_ALT | MOD_CONTROL | MOD_NOREPEAT, ord(letter)):
                    self.screen_hotkey = f"Ctrl+Alt+{letter}"
                    log.info("screen hotkey: %s", self.screen_hotkey)
                    break
                log.warning("hotkey Ctrl+Alt+%s is busy (another program uses it)", letter)
            for letter in "MKQJ":   # первое свободное сочетание (M часто занято Discord/оверлеями)
                if u.RegisterHotKey(None, 2, MOD_ALT | MOD_CONTROL | MOD_NOREPEAT, ord(letter)):
                    self.mic_hotkey = f"Ctrl+Alt+{letter}"
                    log.info("mic toggle hotkey: %s", self.mic_hotkey)
                    break
                log.warning("hotkey Ctrl+Alt+%s is busy (another program uses it)", letter)
            try:
                if self.ui.tray:
                    self.ui.tray.update_menu()
            except Exception:
                pass
            log.info("hotkey Ctrl+Alt+S registered")
            msg = wt.MSG()
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                if msg.message == WM_HOTKEY:
                    if msg.wParam == 4:
                        threading.Thread(target=self.mascot, daemon=True).start()          # Ctrl+Alt+V
                    elif msg.wParam == 3:
                        threading.Thread(target=self.look_at_screen, daemon=True).start()   # Ctrl+Alt+E
                    elif msg.wParam == 2:
                        self.toggle_pause()      # Ctrl+Alt+M — выключить/включить прослушивание
                    else:
                        self.stop_speaking()     # Ctrl+Alt+S — замолчать
        threading.Thread(target=loop, name="hotkey", daemon=True).start()

    def hide_window_for(self, grab):
        """Снимок экрана без окна ассистента: прячем окно, снимаем, показываем обратно."""
        mh = self._mascot_hwnd() if self.ui.mascot_visible else None
        if mh:
            ctypes.windll.user32.ShowWindow(mh, 0)          # робот не должен попасть на снимок и под клик
        try:
            if getattr(self, "autopilot_on", False):
                time.sleep(0.12)
                return grab()                               # окна Ультрона на время автопилота уже убраны
            return self._hide_main_for(grab)
        finally:
            if mh and self.ui.mascot_visible:
                ctypes.windll.user32.ShowWindow(mh, 4)      # SW_SHOWNOACTIVATE — фокус остаётся у программы

    def _hide_main_for(self, grab):
        was = self.ui.any_visible()
        if was:
            self.ui.ops.put(("hide", None))
            if self.ui.hud_visible:
                self.ui.hide_hud()
            time.sleep(0.35)
        try:
            return grab()
        finally:
            if was:
                self.ui.show(auto_hide=self.ui.auto_hide)

    def look_at_screen(self):
        """Ctrl+Alt+E: снимок экрана → «что у меня на экране?» → ответ голосом."""
        import screen
        try:
            screen.capture()                 # снимаем ДО появления окна — оно не закроет экран
        except Exception as e:
            log.warning("screen capture failed: %s", e)
            self.ui.notify("ULTRON", "Не получилось сделать снимок экрана")
            return
        self.ui.show(auto_hide=True)
        self.ui.emit({"type": "toast", "text": "📸 Посмотрел на экран", "ms": 2000})
        q = "Что у меня на экране?"
        self.ui.emit({"type": "user", "text": "📸 " + q})
        if self.voice:
            self.voice.requests.put(("ask", q, None))
        else:
            threading.Thread(target=self.text_only, args=(q, None), daemon=True).start()

    def mascot_place(self):
        """Окно робота — в правый нижний угол рабочей области (над панелью задач)."""
        import ctypes.wintypes as wt
        u = ctypes.windll.user32
        u.FindWindowW.restype = wt.HWND
        hwnd = u.FindWindowW(None, "ULTRON Bot")
        if not hwnd:
            return
        r = wt.RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)      # SPI_GETWORKAREA
        wr = wt.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(wr))
        w, h = wr.right - wr.left, wr.bottom - wr.top
        x, y = r.right - w - 8, r.bottom - h - 4
        ok = u.SetWindowPos(wt.HWND(hwnd), wt.HWND(-1), x, y, 0, 0, 0x0001 | 0x0010)  # TOPMOST, NOSIZE|NOACTIVATE
        rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, 44, 44)   # скруглённые углы
        u.SetWindowRgn(wt.HWND(hwnd), rgn, True)
        log.info("mascot placed at %d,%d (work %d,%d size %dx%d) ok=%s", x, y, r.right, r.bottom, w, h, ok)

    def _mascot_hwnd(self):
        import ctypes.wintypes as wt
        u = ctypes.windll.user32
        u.FindWindowW.restype = wt.HWND
        return u.FindWindowW(None, "ULTRON Bot")

    def mascot_show(self):
        """Показать робота, НЕ забирая фокус (автопилот печатает в активное окно)."""
        self.mascot_place()
        self.ui.mascot_visible = True
        h = self._mascot_hwnd()
        if h:
            ctypes.windll.user32.ShowWindow(h, 4)           # SW_SHOWNOACTIVATE
        else:
            self.ui.mascot.show()
        time.sleep(0.2)
        self.mascot_place()

    # ---------- автопилот: Ультрон сам работает мышью и клавиатурой, робот в углу показывает шаги
    def on_autopilot(self, stage: str, text: str = ""):
        if self.ui.mascot is None:
            return
        if stage == "start":
            self.autopilot_on = True
            self._ap_gen = getattr(self, "_ap_gen", 0) + 1
            self._ap_hud = self.ui.hud_visible
            self.ui.ops.put(("hide", None))                 # экран свободен для работы
            if self.ui.hud_visible:
                self.ui.hide_hud()
            time.sleep(0.3)
            self.mascot_show()
            self.ui.emit({"type": "mascot", "stage": "pilot", "text": text}, only="mascot")
            self._narrate("Включаю автопилот.")
        elif stage in ("step", "say", "ask"):
            self.ui.emit({"type": "mascot", "stage": stage, "text": text}, only="mascot")
            if stage in ("say", "ask"):
                self._narrate(text)
        elif stage == "end":
            self.autopilot_on = False
            gen = self._ap_gen
            self.ui.emit({"type": "mascot", "stage": "end", "text": text or "Готово."}, only="mascot")
            self._narrate(text or "Готово.")

            def later():
                time.sleep(max(7.0, len(text or "") / 14))
                if gen != self._ap_gen or getattr(self, "autopilot_on", False):
                    return
                self.ui.emit({"type": "mascot", "stage": "leave"}, only="mascot")
                time.sleep(1.0)
                self.mascot_hide()
                if getattr(self, "_ap_hud", False):
                    self.ui.show_hud()
            threading.Thread(target=later, daemon=True).start()

    def _narrate(self, text: str):
        if not text or not self.voice or getattr(self.voice, "paused", False):
            return
        lock = self.__dict__.setdefault("_say_lock", threading.Lock())

        def go():
            if not lock.acquire(timeout=6):                 # не накладываем фразы друг на друга
                return
            try:
                self.voice.say(text, mood="calm")
            except Exception as e:
                log.warning("narrate failed: %s", e)
            finally:
                lock.release()
        threading.Thread(target=go, daemon=True).start()

    def autopilot_stop(self):
        try:
            import tasks
            tasks.cancel_all()
        except Exception as e:
            log.warning("autopilot stop failed: %s", e)
        self.ui.emit({"type": "mascot", "stage": "step", "text": "⏹ Останавливаюсь…"}, only="mascot")

    def mascot_hide(self):
        self.ui.mascot_visible = False
        try:
            if self.ui.mascot:
                self.ui.mascot.hide()
        except Exception as e:
            log.warning("mascot hide failed: %s", e)

    def mascot(self):
        """Ctrl+Alt+V: робот прилетает, снимает экран, мозг ищет проблему — робот показывает и говорит, улетает."""
        import screen
        if self.ui.mascot is None or getattr(self, "_mascot_busy", False):
            return
        self._mascot_busy = True
        self.mascot_cancel = False
        try:
            try:
                screen.capture()                 # снимок ДО появления робота
            except Exception as e:
                log.warning("mascot capture failed: %s", e)
                self.ui.notify("ULTRON", "Не получилось сделать снимок экрана")
                return
            self.mascot_show()
            self.ui.emit({"type": "mascot", "stage": "in"}, only="mascot")
            time.sleep(0.9)
            self.ui.emit({"type": "mascot", "stage": "scan"}, only="mascot")
            try:
                import urllib.request
                req = urllib.request.Request(f"http://127.0.0.1:{PORT}/mascot/look", data=b"{}", method="POST",
                                             headers={"X-Altron-Token": config.token(),
                                                      "Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=120) as r:
                    res = json.loads(r.read().decode("utf-8"))
            except Exception as e:
                log.warning("mascot look failed: %s", e)
                res = {"text": "Не получилось разобрать экран — мозг не ответил.", "problem": False}
            if self.mascot_cancel:
                return
            text = res.get("text") or ""
            self.ui.emit({"type": "mascot", "stage": "say", "text": text, "problem": bool(res.get("problem"))},
                         only="mascot")
            self.ui.emit({"type": "sys", "text": "🤖 " + text})
            t0 = time.time()
            if self.voice and not self.paused_voice():
                try:
                    self.voice.say(text, mood="calm")
                except Exception as e:
                    log.warning("mascot say failed: %s", e)
            rest = max(5.0, len(text) / 15 + 2) - (time.time() - t0)
            end = time.time() + max(2.5, rest)
            while time.time() < end and not self.mascot_cancel:
                time.sleep(0.2)
            if self.mascot_cancel:
                return
            self.ui.emit({"type": "mascot", "stage": "leave"}, only="mascot")
            time.sleep(1.0)
            self.mascot_hide()
        finally:
            self._mascot_busy = False

    def paused_voice(self) -> bool:
        return bool(self.voice and getattr(self.voice, "paused", False))

    def on_settings(self, new):
        mic = new.get("MIC_DEVICE")
        if self.voice and mic != getattr(self, "_mic_setting", mic):
            threading.Thread(target=self.voice._reopen, daemon=True).start()
        self._mic_setting = mic

    def on_room(self, text: str):
        """Команда агентов закончила задачу: уведомление, строка в чате и итог голосом."""
        self.ui.notify("ULTRON — Agent Room", text[:200])
        self.ui.show(auto_hide=True)
        self.ui.emit({"type": "sys", "text": text})
        if self.voice and not self.voice.paused:
            for _ in range(60):                       # не перебиваем, если Ультрон сейчас говорит
                if not self.voice.speaking:
                    break
                time.sleep(0.5)
            self.voice.say(text, mood="proud")
        self.ui.hide_later(6)

    def on_notice(self, text: str):
        """Предупреждение по инициативе Альтрона (батарея, диск, память): уведомление + коротко голосом."""
        self.ui.notify("ULTRON", text)
        self.ui.emit({"type": "sys", "text": text})
        if self.voice and not self.voice.speaking and not self.voice.paused:
            self.voice.say(text, mood="concern")

    def on_reminder(self, item):
        title = "Будильник" if item.get("alarm") else "Таймер" if item.get("timer") else "Напоминание"
        self.ui.notify("ULTRON — " + title, item["text"])
        self.ui.show(auto_hide=True)
        self.ui.emit({"type": "sys", "text": f"{title}: {item['text']}"})
        if self.voice and item.get("alarm"):
            for _ in range(5):            # будильник: несколько громких сигналов подряд
                self.voice.beep()
                time.sleep(0.35)
            self.voice.say(item["text"])
        elif self.voice:
            self.voice.beep()
            self.voice.say(("Время вышло. " if item.get("timer") and item["text"] == "Время вышло" else "Напоминаю: ")
                           + (item["text"] if item["text"] != "Время вышло" else ""))
        self.ui.hide_later(4)

    # ---------------------------------------------------------- трей
    def start_tray(self):
        import pystray
        from PIL import Image

        def show(icon=None, item=None):
            self.ui.show(auto_hide=False)

        def settings(icon=None, item=None):
            self.ui.manual()
            self.ui.show_hud()
            self.ui.emit({"type": "page", "page": "settings"}, only="hud")

        def pause(icon=None, item=None):
            self.toggle_pause()

        def quit_(icon=None, item=None):
            self.quit()

        img = Image.open(ICON) if ICON.exists() else Image.new("RGB", (64, 64), (255, 40, 70))
        grey = img.convert("LA").convert("RGBA")
        self.tray_images = (img, grey)
        menu = pystray.Menu(
            pystray.MenuItem("Показать", show, default=True),
            pystray.MenuItem("Во весь экран", lambda icon=None, item=None: self.ui.set_mode("full"),
                             checked=lambda i: self.ui.ui_mode() == "full"),
            pystray.MenuItem("В углу", lambda icon=None, item=None: self.ui.set_mode("corner"),
                             checked=lambda i: self.ui.ui_mode() == "corner"),
            pystray.MenuItem(lambda item: "Посмотреть на экран" + (f"  ({self.screen_hotkey})" if getattr(self, "screen_hotkey", "") else ""),
                             lambda icon=None, item=None: threading.Thread(target=self.look_at_screen, daemon=True).start()),
            pystray.MenuItem(lambda item: "Робот: найди проблему" + (f"  ({self.mascot_hotkey})" if getattr(self, "mascot_hotkey", "") else ""),
                             lambda icon=None, item=None: threading.Thread(target=self.mascot, daemon=True).start()),
            pystray.MenuItem("Замолчать  (Ctrl+Alt+S)", lambda icon=None, item=None: self.stop_speaking()),
            pystray.MenuItem(lambda item: f"Не слушать  ({self.mic_key()})", pause, checked=lambda i: bool(self.voice and self.voice.paused)),
            pystray.MenuItem("Настройки", settings),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Выход", quit_),
        )
        icon = pystray.Icon("ULTRON", img, "ULTRON — скажи «Альтрон»", menu)
        self.ui.tray = icon
        threading.Thread(target=icon.run, name="tray", daemon=True).start()

    def quit(self):
        log.info("exit requested")
        self.quitting = True
        try:
            if self.ui.tray:
                self.ui.tray.stop()
        except Exception:
            pass
        try:
            if self.server:
                self.server.should_exit = True
        except Exception:
            pass
        try:
            import tunnel
            tunnel.stop()
        except Exception:
            pass
        threading.Timer(1.0, lambda: os._exit(0)).start()
        try:
            if self.camera:
                self.camera.stop()                  # камеру освобождаем при выходе
            if self.ui.hud:
                self.ui.hud.destroy()
            if self.ui.window:
                self.ui.window.destroy()
        except Exception:
            pass

    # ---------------------------------------------------------- окно
    def run(self):
        import webview

        if not self.start_core():
            ctypes.windll.user32.MessageBoxW(None, f"Порт {PORT} занят другой программой. ULTRON не может запуститься.",
                                             "ULTRON", 0x10)
            return
        server.hooks.update({
            "show": lambda: self.ui.show(auto_hide=False),
            "mic_pause": lambda v=None: self.toggle_pause(v),
            "voice": lambda: self.voice.info() if self.voice else {"running": False},
            "reminder": self.on_reminder,
            "notice": self.on_notice,
            "room": self.on_room,
            "devices": self.devices,
            "device": self.device,
            "mode": self.on_mode,
            "perf": self.perf,
            "camera_jpeg": lambda: (self.camera.frame_seq, self.camera.frame_jpg) if self.camera and self.camera.running else None,
            "on_settings": self.on_settings,
            "stop": self.stop_speaking,
            "mascot": self.mascot,
            "autopilot": self.on_autopilot,
            "emit": lambda evt: self.ui.emit(evt),
        })
        import screen
        screen.hide_window_for = self.hide_window_for     # снимок экрана — без окна ассистента поверх
        self._mic_setting = config.get("MIC_DEVICE")
        if self.want_voice:
            from voice import VoiceEngine
            self.voice = VoiceEngine(self.ui)
            self.voice.start()
        self.start_tray()
        self.start_hotkey()

        w, h, x, y = WIN_W, WIN_H, None, None

        window = webview.create_window(
            "ULTRON", f"http://127.0.0.1:{PORT}/app/mini.html?desktop=1&v={int(time.time())}", js_api=Api(self),
            width=w, height=h, x=x, y=y, min_size=(300, 200), frameless=True, easy_drag=False,
            on_top=True, hidden=not self.show_on_start, background_color="#030914", text_select=True,
        )
        self.ui.window = window
        self.ui.visible = self.show_on_start

        # большая панель U.L.T.R.O.N.: создаётся сразу (скрытой), показывается хлопками, «я пришёл», из трея
        hud_now = config.get_bool("HUD_ON_START")
        hud = webview.create_window(
            "U.L.T.R.O.N.", f"http://127.0.0.1:{PORT}/app/hud.html?desktop=1&v={int(time.time())}",
            js_api=Api(self, "hud"), width=1380, height=830, min_size=(980, 640), frameless=True,
            easy_drag=False, hidden=not hud_now, background_color="#030914", text_select=False)
        self.ui.hud = hud
        self.ui.hud_visible = hud_now

        # робот-помощник (Ctrl+Alt+V): маленькое прозрачное окно поверх всего, скрыто до вызова
        try:
            self.ui.mascot = webview.create_window(
                "ULTRON Bot", f"http://127.0.0.1:{PORT}/app/mascot.html?v={int(time.time())}",
                js_api=Api(self, "mascot"), width=460, height=380, frameless=True, easy_drag=False,
                on_top=True, hidden=True, background_color="#071324", focus=False)
        except Exception as e:
            log.warning("mascot window failed: %s", e)

        def hud_closing():
            if self.quitting:
                return True
            self.ui.hide_hud()                      # крестик прячет панель, а не закрывает программу
            return False

        hud.events.closing += hud_closing
        if self.voice:
            self.voice.on_activate = lambda: self.ui.show(auto_hide=True)   # хлопки: окно по выбранному режиму

        def on_closed():
            log.warning("window closed event")

        window.events.closed += on_closed

        def on_closing():
            log.info("closing event (quitting=%s)", self.quitting)
            # крестик/Alt+F4 прячут в трей, а не закрывают (кроме «Выход» в трее)
            if self.quitting:
                return True
            threading.Thread(target=self.ui.hide, daemon=True).start()
            return False

        window.events.closing += on_closing
        if self.show_on_start:
            window.events.shown += lambda: threading.Timer(0.3, self.ui.place).start()
        storage = config.DATA / "webview"
        storage.mkdir(exist_ok=True)
        kill_orphan_webviews(storage)
        threading.Thread(target=hang_watchdog, args=(self,), daemon=True).start()
        if os.getenv("ALTRON_DEBUG_PORT"):  # только для автотестов: доступ к окну через CDP
            webview.settings["REMOTE_DEBUGGING_PORT"] = int(os.getenv("ALTRON_DEBUG_PORT"))
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(storage), debug=False)
        log.warning("webview loop ended (quitting=%s)", self.quitting)
        self.quit()


def hang_watchdog(app):
    """Если видимое окно перестало забирать события — записываем, чем заняты потоки (logs/hang.log),
    и «оживляем» окно: перезагружаем страницу (ассистент при этом продолжает работать)."""
    import faulthandler
    dumped = False
    reloaded_at = 0.0
    while True:
        time.sleep(3)
        ui = app.ui
        stale = ui.visible and ui.last_poll and time.time() - ui.last_poll > 12
        if stale and not dumped:
            dumped = True
            with open(config.LOGS / "hang.log", "a", encoding="utf-8") as f:
                f.write(f"\n==== UI hang {time.strftime('%Y-%m-%d %H:%M:%S')} ====\n")
                f.flush()
                faulthandler.dump_traceback(file=f, all_threads=True)
            log.error("window stopped polling, stacks saved to hang.log")
        if stale and ui.window is not None and time.time() - reloaded_at > 30:
            reloaded_at = time.time()
            ui.last_poll = time.time()          # даём странице время загрузиться заново
            url = f"http://127.0.0.1:{PORT}/app/mini.html?desktop=1&v={int(time.time())}"
            log.warning("window not responding — reloading the page")
            # load_url не ждём: если поток окна занят, watchdog не должен зависнуть вместе с ним
            threading.Thread(target=lambda: ui.window.load_url(url), daemon=True).start()
        elif not stale:
            dumped = False


def _log_thread_exc(a):
    logging.getLogger("altron").error("thread crash in %s", a.thread.name if a.thread else "?",
                                      exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


def main():
    threading.excepthook = _log_thread_exc
    args = sys.argv[1:]
    if already_running():
        return
    App(show="--show" in args, voice="--no-voice" not in args).run()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        logging.getLogger("altron").exception("fatal")
        raise

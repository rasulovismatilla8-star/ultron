"""Управление Windows рукой: палец — мышь, тычок — клик.

Включается, когда ты открываешь приложение или окно из голограмм (или кнопкой «Мышь рукой»).
Работает только пока включена камера.

  ☝ указательный палец         → курсор (по основанию пальца — при нажатии не дёргается)
  👆 тычок пальцем              → левый клик
  👆👆 два тычка                 → двойной клик
  👆 тычок и задержать 1 с      → правый клик
  👋 махнуть ладонью влево/вправо → переключить окно (Alt+Tab)
  ✋ открытая ладонь 1 с         → назад к голограммам
  ✊ кулак 1 с                   → выключить камеру
"""
import ctypes
import logging
import math
import time

log = logging.getLogger("altron.handmouse")

VK = {"win": 0x5B, "tab": 0x09, "ctrl": 0x11, "alt": 0x12, "shift": 0x10, "left": 0x25, "right": 0x27,
      "up": 0x26, "down": 0x28, "d": 0x44, "e": 0x45, "esc": 0x1B, "enter": 0x0D}
LEFTDOWN, LEFTUP, RIGHTDOWN, RIGHTUP, WHEEL = 0x0002, 0x0004, 0x0008, 0x0010, 0x0800


class OneEuro:
    """Фильтр «один евро»: курсор стоит спокойно, когда рука почти не движется, и не отстаёт при быстром движении."""

    def __init__(self, min_cutoff=1.2, beta=0.02, d_cutoff=1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.x = self.dx = self.t = None

    @staticmethod
    def _a(cutoff, dt):
        tau = 1 / (2 * math.pi * cutoff)
        return 1 / (1 + tau / dt)

    def __call__(self, x, t):
        if self.x is None:
            self.x, self.dx, self.t = x, 0.0, t
            return x
        dt = max(1e-3, t - self.t)
        dx = (x - self.x) / dt
        self.dx += self._a(self.d_cutoff, dt) * (dx - self.dx)
        cutoff = self.min_cutoff + self.beta * abs(self.dx)
        self.x += self._a(cutoff, dt) * (x - self.x)
        self.t = t
        return self.x


class WinBackend:
    """Настоящие мышь и клавиатура Windows."""

    def __init__(self):
        self.u = ctypes.windll.user32

    def screen(self):
        return self.u.GetSystemMetrics(0), self.u.GetSystemMetrics(1)

    def move(self, x, y):
        self.u.SetCursorPos(int(x), int(y))

    def click(self, right=False, double=False):
        down, up = (RIGHTDOWN, RIGHTUP) if right else (LEFTDOWN, LEFTUP)
        for _ in range(2 if double else 1):
            self.u.mouse_event(down, 0, 0, 0, 0)
            self.u.mouse_event(up, 0, 0, 0, 0)
            time.sleep(0.05)

    def wheel(self, delta: int):
        self.u.mouse_event(WHEEL, 0, 0, int(delta), 0)

    def keys(self, *names):
        codes = [VK[n] for n in names]
        for c in codes:
            self.u.keybd_event(c, 0, 0, 0)
        time.sleep(0.03)
        for c in reversed(codes):
            self.u.keybd_event(c, 0, 2, 0)


ACTIONS = {
    "swipe_right": ("keys", ("alt", "tab"), "Следующее окно"),
    "swipe_left": ("keys", ("alt", "shift", "tab"), "Предыдущее окно"),
}


class HandMouse:
    # рабочая зона кадра: рука ходит в середине кадра, а курсор — по всему экрану
    BOX = (0.2, 0.15, 0.8, 0.75)

    def __init__(self, backend=None, on_action=None):
        self.b = backend or WinBackend()
        self.active = False
        self.on_action = on_action or (lambda name, label: None)
        self.fx, self.fy = OneEuro(), OneEuro()
        self.pos = None
        self.region = None             # (x, y, w, h): курсор только в пределах окна-голограммы
        self.scroll_acc = 0.0

    def start(self, region=None):
        self.region = region
        self.active = True
        self.fx, self.fy = OneEuro(), OneEuro()
        log.info("hand mouse ON")

    def stop(self):
        self.active = False
        log.info("hand mouse OFF")

    def to_screen(self, mx, my):
        x0, y0, x1, y1 = self.BOX
        nx = min(1.0, max(0.0, (mx - x0) / (x1 - x0)))
        ny = min(1.0, max(0.0, (my - y0) / (y1 - y0)))
        if self.region:                 # голограмма: та же рука ведёт курсор только по окну — точнее
            rx, ry, rw, rh = self.region
            return rx + 4 + nx * (rw - 8), ry + 4 + ny * (rh - 8)
        w, h = self.b.screen()
        return nx * (w - 1), ny * (h - 1)

    def feed(self, g: dict, t: float | None = None) -> str | None:
        """Событие трекера → движение/клик/клавиши. Возвращает выполненное действие (для подсказки на экране)."""
        if not self.active:
            return None
        t = t if t is not None else time.time()
        ev, gest = g.get("event"), g.get("gesture")
        if ev in ("back", "exit"):
            self.stop()
            self.on_action(ev, "Назад к голограммам" if ev == "back" else "Камера выключена")
            return ev
        # курсор ведёт основание пальца; пока палец «нажат» — курсор стоит, чтобы клик попал точно
        if gest in ("point", "pinch", None) and g.get("x") is not None and (g.get("press") or 0) < 0.4:
            x, y = self.to_screen(g["x"], g["y"])
            x, y = self.fx(x, t), self.fy(y, t)
            self.pos = (x, y)
            self.b.move(x, y)
        # два пальца вверх/вниз — прокрутка, как пальцем по сенсорному экрану
        sc = g.get("scroll") or 0.0
        if g.get("gesture") == "two" and sc:
            self.scroll_acc += sc * 120
            step = int(self.scroll_acc / 40) * 40
            if step:
                self.b.wheel(step)
                self.scroll_acc -= step
            return "scroll" if step else None
        if ev in ("swipe_left", "swipe_right") and self.region:
            self.on_action(ev, "Следующее окно" if ev == "swipe_right" else "Предыдущее окно")
            return ev                       # в голограмме взмах листает окна-голограммы (решает приложение)
        if ev == "tap":
            self.b.click()
            return "click"
        if ev == "double_tap":
            # первый тычок уже кликнул; второй клик в том же месте за <0,5 с Windows сама считает двойным
            self.b.click()
            self.on_action("double", "Двойной клик")
            return "double"
        if ev == "tap_hold":
            self.b.click(right=True)
            self.on_action("right", "Правая кнопка")
            return "right"
        if ev in ACTIONS:
            kind, args, label = ACTIONS[ev]
            self.b.keys(*args)
            self.on_action(ev, label)
            return ev
        return None

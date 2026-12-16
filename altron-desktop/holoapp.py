"""Приложение-голограмма: настоящее окно программы поверх камеры, полупрозрачное, как у Старка.

Окно ставится по центру поверх панели U.L.T.R.O.N. (которая показывает камеру), становится полупрозрачным
(сквозь него видна камера) и «поверх всех». Палец ведёт настоящий курсор только в пределах этого окна,
тычок кликает прямо в программу — как по сенсорному экрану. При выходе всё возвращается как было:
положение, размер, прозрачность, «поверх всех».

Ограничение Windows: окна программ, запущенных «от имени администратора» (у тебя так открыт VS Code),
обычная программа менять и нажимать не может — для них Ультрон честно об этом скажет.
"""
import ctypes
import ctypes.wintypes as wt
import logging

log = logging.getLogger("altron.holoapp")
u = ctypes.windll.user32
k32 = ctypes.windll.kernel32

GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TOPMOST = 0x00080000, 0x00000008
LWA_ALPHA = 0x2
HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
SWP_SHOWWINDOW, SWP_NOACTIVATE = 0x0040, 0x0010
SW_RESTORE = 9

u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
u.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
u.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
u.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.DWORD, ctypes.c_ubyte, wt.DWORD]
u.GetLayeredWindowAttributes.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_ubyte),
                                         ctypes.POINTER(wt.DWORD)]


def scale() -> float:
    """Во сколько раз координаты WinAPI крупнее «логических» пикселей (масштаб Windows), для рамки в панели."""
    try:
        u.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        u.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        if u.GetAwarenessFromDpiAwarenessContext(u.GetThreadDpiAwarenessContext()) == 0:
            return 1.0
        return (u.GetDpiForSystem() or 96) / 96
    except Exception:
        return 1.0


def area() -> tuple[int, int, int, int]:
    """Где стоит голограмма: по центру рабочей области, ниже верхней строки панели и выше подсказок."""
    work = wt.RECT()
    u.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0)
    k = scale()
    ww, wh = work.right - work.left, work.bottom - work.top
    top, bottom = int(118 * k), int(64 * k)
    w = int(ww * 0.84)
    h = wh - top - bottom
    return work.left + (ww - w) // 2, work.top + top, w, h


class HoloApp:
    def __init__(self):
        self.hwnd = None
        self.saved = None

    def enter(self, hwnd: int, alpha: int = 215) -> dict:
        """Поставить окно голограммой. {"ok", "rect", "elevated", "title"}."""
        self.leave()
        hwnd = int(hwnd)
        if not u.IsWindow(hwnd):
            return {"ok": False, "error": "окно уже закрыто"}
        r = wt.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r))
        ex = u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        key, a, flags = wt.DWORD(), ctypes.c_ubyte(255), wt.DWORD()
        had_alpha = bool(ex & WS_EX_LAYERED) and u.GetLayeredWindowAttributes(hwnd, ctypes.byref(key), ctypes.byref(a), ctypes.byref(flags))
        self.saved = {"rect": (r.left, r.top, r.right - r.left, r.bottom - r.top), "ex": ex,
                      "alpha": a.value if had_alpha and flags.value & LWA_ALPHA else None,
                      "zoomed": bool(u.IsZoomed(hwnd))}
        if u.IsIconic(hwnd) or u.IsZoomed(hwnd):
            u.ShowWindow(hwnd, SW_RESTORE)
        x, y, w, h = area()
        u.SetWindowPos(hwnd, HWND_TOPMOST, x, y, w, h, SWP_SHOWWINDOW)
        k32.SetLastError(0)
        u.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED)
        elevated = k32.GetLastError() == 5          # ERROR_ACCESS_DENIED — окно «от администратора»
        if not elevated:
            u.SetLayeredWindowAttributes(hwnd, 0, max(120, min(255, int(alpha))), LWA_ALPHA)
        u.keybd_event(0x12, 0, 0, 0)                 # короткий Alt — Windows разрешает отдать окну фокус
        u.SetForegroundWindow(hwnd)
        u.keybd_event(0x12, 0, 2, 0)
        self.hwnd = hwnd
        n = u.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        log.info("holo app ON: %s %s elevated=%s", hwnd, buf.value[:60], elevated)
        return {"ok": True, "rect": [x, y, w, h], "k": scale(), "elevated": elevated, "title": buf.value}

    def leave(self):
        """Вернуть окно как было."""
        hwnd, s = self.hwnd, self.saved
        self.hwnd, self.saved = None, None
        if not hwnd or not s or not u.IsWindow(hwnd):
            return
        try:
            if s["alpha"] is not None:
                u.SetLayeredWindowAttributes(hwnd, 0, s["alpha"], LWA_ALPHA)
            else:
                u.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
            u.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, s["ex"])
            x, y, w, h = s["rect"]
            topmost = HWND_TOPMOST if s["ex"] & WS_EX_TOPMOST else HWND_NOTOPMOST
            u.SetWindowPos(hwnd, topmost, x, y, w, h, SWP_NOACTIVATE)
            if s["zoomed"]:
                u.ShowWindow(hwnd, 3)
            log.info("holo app OFF: %s", hwnd)
        except Exception as e:
            log.warning("holo app restore failed: %s", e)

"""Голограммы для режима камеры: все приложения Windows и открытые окна.

- Приложения — тот же список, что в меню «Пуск» (PowerShell Get-StartApps: обычные программы и из Microsoft Store),
  с настоящими иконками из ярлыков. Иконки извлекаются один раз и кешируются в %APPDATA%\\ALTRON\\holo_icons.json.
  Запуск — через shell:AppsFolder\\<AppID>, как это делает само меню «Пуск».
- Открытые окна — живые снимки окон (PrintWindow), уменьшенные до 320 пикселей; свёрнутые — только иконкой.
Ничего не сохраняется, кроме кеша иконок; снимки окон живут только в памяти и только пока открыта камера.
"""
import base64
import ctypes
import ctypes.wintypes as wt
import io
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import config

log = logging.getLogger("altron.holo")
CREATE_NO_WINDOW = 0x08000000
ICONS = config.DATA / "holo_icons.json"
SKIP = re.compile(r"(uninstall|удал|help|справк|readme|read me|документац|documentation|release notes|"
                  r"website|веб-сайт|license|лиценз|what's new|support|поддержк|debug|диагност|install|setup|"
                  r"установ|services|codec|splitter|tweak|reporter|lav (audio|video|splitter)|directvobsub|"
                  r"graphstudio|database compare|faq|frequently asked|crash|updater|обновлени)", re.I)
USAGE = config.DATA / "holo_usage.json"
# что обычно открывают чаще всего — первые кандидаты в «Избранное» (если установлено)
POPULAR = ["google chrome", "chrome", "microsoft edge", "firefox", "яндекс", "visual studio code", "cursor", "telegram",
           "whatsapp", "discord", "spotify", "word", "excel", "powerpoint", "capcut", "blender", "steam", "zoom",
           "obs studio", "проводник", "file explorer", "калькулятор", "calculator", "параметры", "settings",
           "chatgpt", "claude", "github desktop", "notepad", "блокнот", "paint", "aimp", "vlc", "instagram"]
_apps = {"items": None, "ts": 0.0}
_lock = threading.Lock()


def _ps(script: str, timeout=60) -> str:
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                       capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
    return r.stdout.decode("utf-8", "replace")


def _start_menu_links() -> dict:
    """Имя ярлыка (как в «Пуске») → путь к .lnk — чтобы взять из него иконку."""
    out = {}
    for d in (Path(os.getenv("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
              Path(os.getenv("ProgramData", "C:/ProgramData")) / "Microsoft/Windows/Start Menu/Programs"):
        if d.exists():
            for p in d.rglob("*.lnk"):
                out.setdefault(p.stem.lower(), str(p))
    return out


def _icons_for(paths: list) -> dict:
    """Иконки 48×48 PNG (base64) для ярлыков/программ — одним вызовом PowerShell, с кешем по дате файла."""
    try:
        cache = json.loads(ICONS.read_text(encoding="utf-8"))
    except Exception:
        cache = {}
    need = []
    for p in paths:
        try:
            k = f"v2|{p}|{int(os.path.getmtime(p))}"
        except OSError:
            continue
        if k not in cache:
            need.append((k, p))
    if need:
        lst = "\n".join(p for _, p in need)
        script = (
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Add-Type -AssemblyName System.Drawing;"
            "$paths = @'\n" + lst + "\n'@ -split \"`n\";"
            "foreach ($p in $paths) { $p=$p.Trim(); if (-not $p) { continue }; try {"
            " $src=$p; if ($p -like '*.lnk') { try { $t=(New-Object -ComObject WScript.Shell).CreateShortcut($p).TargetPath;"
            " if ($t -and (Test-Path $t) -and -not (Test-Path $t -PathType Container)) { $src=$t } } catch {} };"
            " $ic=[System.Drawing.Icon]::ExtractAssociatedIcon($src); $bmp=$ic.ToBitmap();"
            " $sm=New-Object System.Drawing.Bitmap 48,48; $g=[System.Drawing.Graphics]::FromImage($sm);"
            " $g.InterpolationMode='HighQualityBicubic'; $g.DrawImage($bmp,0,0,48,48);"
            " $ms=New-Object IO.MemoryStream; $sm.Save($ms,[System.Drawing.Imaging.ImageFormat]::Png);"
            " Write-Output ($p + '|' + [Convert]::ToBase64String($ms.ToArray())) } catch { Write-Output ($p + '|') } }")
        try:
            got = {}
            for line in _ps(script, timeout=180).splitlines():
                if "|" in line:
                    path, b64 = line.rsplit("|", 1)
                    got[path.strip()] = b64.strip()
            for k, p in need:
                cache[k] = got.get(p, "")
            ICONS.write_text(json.dumps(cache), encoding="utf-8")
            log.info("holo: extracted %d icons", len(need))
        except Exception as e:
            log.warning("icon extraction failed: %s", e)
    res = {}
    for p in paths:
        try:
            res[p] = cache.get(f"v2|{p}|{int(os.path.getmtime(p))}", "")
        except OSError:
            res[p] = ""
    return res


def apps(force: bool = False) -> list:
    """Все приложения «Пуска»: [{"name", "appid", "icon"}] по алфавиту (кеш на 10 минут)."""
    with _lock:
        if _apps["items"] is not None and not force and time.time() - _apps["ts"] < 600:
            return _apps["items"]
        try:
            raw = _ps("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress")
            data = json.loads(raw) if raw.strip() else []
            if isinstance(data, dict):
                data = [data]
        except Exception as e:
            log.warning("Get-StartApps failed: %s", e)
            data = []
        links = _start_menu_links()
        items, seen = [], set()
        for a in data:
            name, appid = (a.get("Name") or "").strip(), (a.get("AppID") or "").strip()
            if not name or not appid or SKIP.search(name) or name.lower() in seen:
                continue
            seen.add(name.lower())
            src = links.get(name.lower())
            if not src and re.match(r"^[a-z]:\\", appid, re.I) and os.path.exists(appid):
                src = appid                      # AppID обычной программы — это путь к exe
            items.append({"name": name, "appid": appid, "src": src})
        icons = _icons_for([i["src"] for i in items if i["src"]])
        for i in items:
            i["icon"] = icons.get(i.pop("src") or "", "")
        items.sort(key=lambda i: i["name"].lower())
        _mark_favorites(items)
        _apps.update(items=items, ts=time.time())
        log.info("holo: %d apps", len(items))
        return items


def _usage() -> dict:
    try:
        return json.loads(USAGE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _mark_favorites(items: list):
    """fav — место в «Избранном»: сначала то, что ты сам чаще открываешь из голограмм, потом популярное."""
    used = _usage()
    for i in items:
        i["fav"] = 0
    ranked = sorted((i for i in items if used.get(i["appid"])), key=lambda i: -used[i["appid"]])
    for i in items:
        nm = i["name"].lower()
        if i not in ranked and any(nm == p or nm.startswith(p + " ") for p in POPULAR):
            ranked.append(i)
    for n, i in enumerate(ranked[:18], 1):
        i["fav"] = n


def launch(appid: str) -> bool:
    """Открыть приложение так же, как из меню «Пуск» (и запомнить — для «Избранного»)."""
    if not appid:
        return False
    try:
        used = _usage()
        used[appid] = used.get(appid, 0) + 1
        USAGE.write_text(json.dumps(used, ensure_ascii=False), encoding="utf-8")
        if _apps["items"]:
            _mark_favorites(_apps["items"])
    except Exception:
        pass
    try:
        if re.match(r"^[a-z]:\\", appid, re.I) and os.path.exists(appid):
            os.startfile(appid)
        else:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{appid}"], creationflags=CREATE_NO_WINDOW)
        return True
    except Exception as e:
        log.warning("launch %s failed: %s", appid, e)
        return False


# ---------------------------------------------------------------- снимки открытых окон

class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


def snapshot(hwnd: int, width: int = 320) -> str:
    """Живой снимок окна (даже если оно закрыто другими) → JPEG base64. Свёрнутое окно → ""."""
    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    if u.IsIconic(hwnd):
        return ""
    r = wt.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    if w < 50 or h < 50:
        return ""
    hdc = u.GetWindowDC(hwnd)
    mdc = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, h)
    old = g.SelectObject(mdc, bmp)
    try:
        u.PrintWindow(hwnd, mdc, 2)                       # PW_RENDERFULLCONTENT — и для окон с видеокартой
        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        g.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
        from PIL import Image
        img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
        img.thumbnail((width, width))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=70)
        return base64.b64encode(out.getvalue()).decode("ascii")
    except Exception as e:
        log.debug("snapshot %s failed: %s", hwnd, e)
        return ""
    finally:
        g.SelectObject(mdc, old)
        g.DeleteObject(bmp)
        g.DeleteDC(mdc)
        u.ReleaseDC(hwnd, hdc)


def windows(limit: int = 9) -> list:
    """Открытые окна (кроме самого Ультрона) со снимками: [{"hwnd", "title", "app", "thumb", "minimized"}]."""
    import context
    out = []
    for w in context.windows():
        if w["title"] in ("U.L.T.R.O.N.", "ULTRON"):
            continue
        out.append({"hwnd": w["hwnd"], "title": w["title"][:80], "app": w["app"], "minimized": w["minimized"],
                    "thumb": snapshot(w["hwnd"])})
        if len(out) >= limit:
            break
    return out


def focus(hwnd: int) -> bool:
    import actions
    return actions.focus(int(hwnd))


_wins = {"items": [], "ts": 0.0, "busy": False}


def windows_cached() -> list:
    """Для панели: сразу отдаём последний список, а свежие снимки делаем в фоне (не тормозим мост окна)."""
    if not _wins["busy"] and time.time() - _wins["ts"] > 2.5:
        _wins["busy"] = True

        def work():
            try:
                _wins["items"] = windows()
                _wins["ts"] = time.time()
            finally:
                _wins["busy"] = False
        threading.Thread(target=work, name="holo-windows", daemon=True).start()
        if not _wins["items"]:
            for _ in range(30):                 # самый первый раз — подождём до 1,5 с
                time.sleep(0.05)
                if not _wins["busy"]:
                    break
    return _wins["items"]

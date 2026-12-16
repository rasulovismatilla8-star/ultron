"""Доступ к ALTRON из любого места через HTTPS-туннель.

Вариант 1 (работает сразу, без аккаунта): Cloudflare Quick Tunnel.
  Программа tools/cloudflared.exe создаёт адрес вида https://xxxx.trycloudflare.com.
  Минус: адрес меняется при каждом запуске (его показывает окно «Настройки» + QR-код).
Вариант 2 (постоянный адрес): Tailscale — см. ALTRON_ОБЪЯСНЕНИЕ.md, раздел 6.
"""
import logging
import re
import subprocess
import threading
import time

import config

log = logging.getLogger("altron.tunnel")

URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")

_state = {"proc": None, "url": "", "status": "off", "error": ""}
_lock = threading.Lock()


def exe_path():
    p = config.ROOT / "tools" / "cloudflared.exe"
    return p if p.exists() else None


def status() -> dict:
    with _lock:
        alive = _state["proc"] is not None and _state["proc"].poll() is None
        if _state["proc"] is not None and not alive and _state["status"] == "on":
            _state["status"] = "error"
            _state["error"] = "cloudflared неожиданно завершился"
        return {"status": _state["status"], "url": _state["url"], "error": _state["error"],
                "available": exe_path() is not None}


def _reader(proc):
    for raw in iter(proc.stdout.readline, b""):
        line = raw.decode("utf-8", "ignore")
        m = URL_RE.search(line)
        if m:
            with _lock:
                _state["url"] = m.group(0)
                _state["status"] = "on"
            log.info("tunnel url: %s", m.group(0))
    with _lock:
        if _state["proc"] is proc and _state["status"] != "off":
            _state["status"] = "error"
            _state["error"] = "туннель закрылся"


def start(port: int):
    exe = exe_path()
    if not exe:
        with _lock:
            _state.update(status="error", error="нет файла tools/cloudflared.exe")
        return status()
    stop()
    proc = subprocess.Popen(
        [str(exe), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=0x08000000,
    )
    with _lock:
        _state.update(proc=proc, url="", status="starting", error="")
    threading.Thread(target=_reader, args=(proc,), daemon=True).start()
    for _ in range(40):
        time.sleep(0.5)
        if status()["url"] or proc.poll() is not None:
            break
    return status()


def stop():
    with _lock:
        p = _state["proc"]
        _state.update(proc=None, url="", status="off", error="")
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(5)
        except Exception:
            p.kill()

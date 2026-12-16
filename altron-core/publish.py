"""Публикация проектов: «опубликуй змейку» → репозиторий на GitHub, а у сайтов — живая ссылка GitHub Pages.

- Любой проект заливается в публичный репозиторий github.com/<ты>/<имя-проекта> (повторная публикация — новый коммит).
- Сайты и браузерные игры (index.html в корне) сразу получают адрес https://<ты>.github.io/<имя-проекта>/.
- Файлы копируются в отдельную папку данных Ультрона — в сам проект ничего не дописывается;
  секреты (.env, ключи, базы) и служебные папки не публикуются.
- Нужен вход в GitHub (один раз): Ультрон открывает окно входа GitHub CLI, входишь ты сам — пароли он не вводит.
- По желанию — Vercel: «опубликуй змейку на vercel».
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import config

log = logging.getLogger("altron.publish")
STAGE = config.DATA / "publish"
STORE = config.DATA / "published.json"
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x00000010
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".vercel", ".venv", "venv", ".idea", ".vscode", "dist-electron"}
SKIP_FILE = re.compile(r"(^\.env|\.pem$|\.key$|\.pfx$|\.p12$|^id_rsa|secret|credential|\.sqlite3?$|\.db$|"
                       r"\.blend1?$|\.psd$|\.exe$|\.msi$|\.zip$|\.7z$|\.rar$)", re.I)
MAX_FILE = 50 * 1024 * 1024                    # GitHub не принимает файлы больше 100 МБ — берём с запасом
KEEP = (".git", ".vercel")                     # привязки к репозиторию/проекту сохраняем между публикациями

_jobs: dict[str, dict] = {}
_lock = threading.Lock()
on_change = None                               # fn(job) — сервер сообщает панели


# ---------------------------------------------------------------- состояние

def _load() -> dict:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def published() -> dict:
    return _load()


def _save(name: str, **kw):
    data = _load()
    data[name] = {**(data.get(name) or {}), **kw, "ts": time.time()}
    STORE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return (s or "project")[:60]


def state(name: str = "") -> dict:
    with _lock:
        if name:
            return dict(_jobs.get(name) or {})
        return {k: dict(v) for k, v in _jobs.items()}


def _set(name: str, **kw):
    with _lock:
        job = _jobs.setdefault(name, {"name": name})
        job.update(kw, ts=time.time())
        snap = dict(job)
    if on_change:
        try:
            on_change(snap)
        except Exception:
            pass


# ---------------------------------------------------------------- копия проекта

def _stage(src: Path) -> Path:
    dst = STAGE / slug(src.name)
    saved = []
    for k in KEEP:
        if (dst / k).exists():
            tmp = STAGE / f".keep-{dst.name}{k}"
            shutil.rmtree(tmp, ignore_errors=True)
            shutil.move(str(dst / k), str(tmp))
            saved.append((k, tmp))
    shutil.rmtree(dst, ignore_errors=True)
    dst.mkdir(parents=True)
    skipped = []
    for f in src.rglob("*"):
        rel = f.relative_to(src)
        if any(part in SKIP_DIRS for part in rel.parts) or not f.is_file():
            continue
        if SKIP_FILE.search(f.name) or f.stat().st_size > MAX_FILE:
            skipped.append(str(rel))
            continue
        out = dst / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, out)
    for k, tmp in saved:
        shutil.move(str(tmp), str(dst / k))
    if skipped:
        log.info("publish %s: skipped %s", src.name, skipped[:10])
    return dst


# ---------------------------------------------------------------- GitHub

def gh_path() -> str | None:
    for c in (shutil.which("gh"), r"C:\Program Files\GitHub CLI\gh.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Programs\GitHub CLI\gh.exe")):
        if c and Path(c).is_file():
            return c
    return None


def _run(args: list, cwd: Path | None = None, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=str(cwd) if cwd else None, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, creationflags=CREATE_NO_WINDOW,
                          env={**os.environ, "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"})


def gh_user() -> str:
    gh = gh_path()
    if not gh:
        return ""
    p = _run([gh, "api", "user", "--jq", ".login"], timeout=30)
    return p.stdout.strip() if p.returncode == 0 else ""


def login() -> str:
    """Открыть окно входа в GitHub (вход делает сам человек в браузере)."""
    gh = gh_path()
    if not gh:
        return "GitHub CLI не установлен. Скажи «установи github cli» или поставь его с cli.github.com."
    subprocess.Popen([gh, "auth", "login", "--hostname", "github.com", "--git-protocol", "https", "--web"],
                     creationflags=CREATE_NEW_CONSOLE)
    return ("Открыл окно входа в GitHub: нажми Enter, в браузере вставь код из окна и подтверди. "
            "Потом снова скажи «опубликуй …».")


def _git(dst: Path, *args, timeout: int = 180) -> subprocess.CompletedProcess:
    gh = gh_path().replace("\\", "/")
    # учётные данные для push берём у GitHub CLI только на эту команду — глобальные настройки git не трогаем
    return _run(["git", "-c", "credential.helper=", "-c", f"credential.helper=!'{gh}' auth git-credential",
                 "-c", "core.autocrlf=false", *args], cwd=dst, timeout=timeout)


def _github(name: str, src: Path):
    gh = gh_path()
    if not gh:
        _set(name, state="error", text="Нужен GitHub CLI — его нет на компьютере.")
        return
    _set(name, state="auth", text="Проверяю вход в GitHub…")
    user = gh_user()
    if not user:
        msg = login()
        _set(name, state="error", text="Сначала нужно один раз войти в GitHub. " + msg, login=True)
        return
    _set(name, state="copy", text="Готовлю файлы…")
    dst = _stage(src)
    repo = slug(src.name)
    web = (dst / "index.html").is_file()
    pages_url = f"https://{user.lower()}.github.io/{repo}/"
    if web:
        (dst / ".nojekyll").write_text("", encoding="utf-8")      # Pages отдаёт файлы как есть
    if not (dst / "README.md").exists():
        (dst / "README.md").write_text(
            f"# {src.name}\n\nСделано с помощью U.L.T.R.O.N.\n" + (f"\n**Открыть:** {pages_url}\n" if web else ""),
            encoding="utf-8")
    if not (dst / ".git").exists():
        _git(dst, "init", "-b", "main")
    _git(dst, "add", "-A")
    if _git(dst, "diff", "--cached", "--quiet").returncode != 0:
        c = _git(dst, "-c", f"user.name={user}", "-c", f"user.email={user}@users.noreply.github.com",
                 "commit", "-m", f"Публикация из U.L.T.R.O.N. — {time.strftime('%d.%m.%Y %H:%M')}")
        if c.returncode != 0:
            raise RuntimeError("git commit: " + (c.stderr or c.stdout)[-200:])
    _set(name, state="repo", text="Создаю репозиторий на GitHub…")
    full = f"{user}/{repo}"
    if _run([gh, "repo", "view", full, "--json", "name"], timeout=30).returncode != 0:
        p = _run([gh, "repo", "create", full, "--public", "--description", f"{src.name} — сделано с U.L.T.R.O.N."], timeout=60)
        if p.returncode != 0:
            raise RuntimeError("gh repo create: " + (p.stderr or p.stdout)[-300:])
    url = f"https://github.com/{full}.git"
    if _git(dst, "remote", "get-url", "origin").returncode != 0:
        _git(dst, "remote", "add", "origin", url)
    else:
        _git(dst, "remote", "set-url", "origin", url)
    _set(name, state="push", text="Заливаю файлы…")
    p = _git(dst, "push", "-u", "origin", "main", "--force-with-lease", timeout=600)
    if p.returncode != 0:
        p = _git(dst, "push", "-u", "origin", "main", "--force", timeout=600)   # репозиторий ведёт Ультрон — его копия главная
        if p.returncode != 0:
            raise RuntimeError("git push: " + (p.stderr or p.stdout)[-300:])
    repo_url = f"https://github.com/{full}"
    site = ""
    if web:
        _set(name, state="pages", text="Включаю GitHub Pages…")
        p = _run([gh, "api", "-X", "POST", f"repos/{full}/pages", "-f", "source[branch]=main", "-f", "source[path]=/"],
                 timeout=60)
        if p.returncode == 0 or "already" in (p.stdout + p.stderr).lower() or "409" in p.stderr:
            site = pages_url
        else:
            log.warning("pages failed: %s", (p.stderr or p.stdout)[-300:])
    _save(name, github=repo_url, url=site or repo_url, target="github")
    log.info("published %s → %s %s", name, repo_url, site)
    note = " Сайт заработает через минуту-две, пока GitHub его собирает." if site else ""
    _set(name, state="done", url=site or repo_url, github=repo_url,
         text=f"Опубликовано на GitHub: {repo_url}" + (f" · сайт: {site}" if site else "") + note)


# ---------------------------------------------------------------- Vercel (по желанию)

URL_RE = re.compile(r"https://[a-z0-9\-.]+\.vercel\.app", re.I)


def _vercel(name: str, src: Path):
    if not (src / "index.html").is_file():
        _set(name, state="error", text="На Vercel публикую только сайты (index.html в корне).")
        return
    _set(name, state="copy", text="Готовлю файлы…")
    dst = _stage(src)
    npx = shutil.which("npx.cmd") or shutil.which("npx")
    if not npx:
        _set(name, state="error", text="Нужен Node.js (npx), чтобы публиковать на Vercel.")
        return
    _set(name, state="deploy", text="Выкладываю на Vercel… (первый раз — пару минут)")
    p = _run([npx, "--yes", "vercel@latest", "deploy", "--prod", "--yes"], cwd=dst, timeout=600)
    out = (p.stdout or "") + "\n" + (p.stderr or "")
    alias = re.search(r"Aliased:\s*(https://\S+)", out)
    urls = URL_RE.findall(out)
    url = (alias.group(1).strip() if alias else (urls[-1] if urls else "")).rstrip(".,)")
    if p.returncode != 0 or not url:
        tail = " ".join(out.strip().splitlines()[-3:])[:300]
        raise RuntimeError(tail or "Vercel не вернул ссылку")
    prev = _load().get(name) or {}
    _save(name, vercel=url, **({} if prev.get("url", "").startswith("https://") and ".github.io" in prev.get("url", "") else {"url": url}))
    _set(name, state="done", url=url, vercel=url, target="vercel", text=f"Опубликовано на Vercel: {url}")


def _worker(name: str, src: Path, target: str):
    try:
        (_vercel if target == "vercel" else _github)(name, src)
    except subprocess.TimeoutExpired:
        _set(name, state="error", text="Сервис не ответил вовремя — попробуй ещё раз.")
    except Exception as e:
        log.exception("publish failed")
        _set(name, state="error", text=f"Не получилось опубликовать: {str(e)[:300]}")


BUSY = ("auth", "copy", "repo", "push", "pages", "deploy")


def start(src: Path, target: str = "github") -> tuple[bool, str]:
    """Запустить публикацию в фоне. (ok, текст для ответа)."""
    name = src.name
    if state(name).get("state") in BUSY:
        return False, f"«{name}» уже публикуется."
    if target == "vercel" and not (src / "index.html").is_file():
        return False, f"«{name}» — не сайт, на Vercel его не выложить. Могу на GitHub: скажи «опубликуй {name}»."
    _set(name, state="copy", text="Готовлю файлы…", url="", login=False, target=target)
    threading.Thread(target=_worker, args=(name, src, target), daemon=True, name="publish").start()
    where = "на Vercel" if target == "vercel" else "на GitHub"
    return True, f"Публикую «{name}» {where}. Как будет ссылка — скажу."


def vercel_user() -> str:
    """Имя аккаунта Vercel CLI (если вход уже выполнен), токен не читаем наружу."""
    import os
    try:
        f = Path(os.environ.get("APPDATA", "")) / "com.vercel.cli" / "Data" / "auth.json"
        d = json.loads(f.read_text(encoding="utf-8"))
        return ((d.get("cachedUser") or {}).get("username") or "") if d.get("token") else ""
    except Exception:
        return ""


def wants(text: str) -> bool:
    t = (text or "").strip()
    return bool(re.match(r"^\W*(ультрон\W+)?(опубликуй|выложи|задеплой|залей)\w*\s", t, re.I))


def target_of(text: str) -> str:
    return "vercel" if re.search(r"vercel|версел|верцел", text or "", re.I) else "github"


LOGIN_RE = re.compile(r"(войди|вход|подключи|залогинь\w*|авториз\w*)\s+(в\s+|на\s+)?(github|гитхаб|гит\s?хаб)", re.I)


def wants_login(text: str) -> bool:
    return bool(LOGIN_RE.search(text or ""))


# ---------------------------------------------------------------- сводка GitHub для главной панели

_sum = {"ts": 0.0, "data": None}


def summary(force: bool = False) -> dict:
    """Аккаунт, число репозиториев, последние репозитории и активность по неделям (кеш 10 минут)."""
    if not force and _sum["data"] and time.time() - _sum["ts"] < 600:
        return _sum["data"]
    gh = gh_path()
    data = {"login": "", "repos": 0, "recent": [], "weeks": [0] * 12, "published": len(_load()), "cli": bool(gh),
            "vercel": vercel_user()}
    if gh:
        p = _run([gh, "api", "user"], timeout=30)
        if p.returncode == 0:
            try:
                u = json.loads(p.stdout)
                data["login"] = u.get("login", "")
                data["repos"] = int(u.get("public_repos", 0)) + int(u.get("total_private_repos", 0) or 0)
                data["avatar"] = u.get("avatar_url", "")
            except Exception:
                pass
            r = _run([gh, "api", "user/repos?sort=pushed&per_page=100&affiliation=owner"], timeout=30)
            if r.returncode == 0:
                try:
                    import datetime as dt
                    repos = json.loads(r.stdout)
                    now = time.time()
                    for rp in repos:
                        ts = dt.datetime.fromisoformat(rp["pushed_at"].replace("Z", "+00:00")).timestamp()
                        wk = int((now - ts) // (7 * 86400))
                        if 0 <= wk < 12:
                            data["weeks"][11 - wk] += 1
                    data["recent"] = [{"name": rp["name"], "url": rp["html_url"], "lang": rp.get("language") or "",
                                       "pushed": rp["pushed_at"], "private": rp.get("private", False)} for rp in repos[:6]]
                    data["repos"] = max(data["repos"], len(repos))
                except Exception as e:
                    log.warning("github summary parse failed: %s", e)
    _sum.update(ts=time.time(), data=data)
    return data

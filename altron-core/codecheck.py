"""Проверка кода из ответа БЕЗ запуска: разбираем Python и чиним простые промахи нейросети.

- забытый `import math` / `from collections import Counter` для стандартной библиотеки — дописываем сами;
- синтаксическая ошибка — честно предупреждаем, в какой строке;
- лишние пробелы в концах строк (артефакт markdown) — убираем.
Код НЕ запускается: просьба «скрипт для переименования файлов» не должна сама переименовать файлы.
"""
import ast
import builtins
import re

STDLIB = {
    "math", "os", "re", "json", "random", "time", "datetime", "sys", "collections", "itertools", "functools",
    "pathlib", "shutil", "subprocess", "string", "heapq", "bisect", "statistics", "typing", "csv", "glob",
    "hashlib", "base64", "uuid", "decimal", "fractions", "copy", "operator", "textwrap", "asyncio", "logging",
    "sqlite3", "threading", "argparse", "tempfile", "io", "pickle", "pprint", "dataclasses", "enum", "secrets",
    "socket", "struct", "zipfile", "calendar", "platform", "getpass", "traceback", "inspect", "unittest",
}
FROM_NAMES = {
    "defaultdict": "collections", "Counter": "collections", "deque": "collections", "OrderedDict": "collections",
    "namedtuple": "collections", "Path": "pathlib", "lru_cache": "functools", "reduce": "functools",
    "partial": "functools", "wraps": "functools", "heappush": "heapq", "heappop": "heapq", "heapify": "heapq",
    "dataclass": "dataclasses", "List": "typing", "Dict": "typing", "Optional": "typing",
    "Tuple": "typing", "Any": "typing", "Union": "typing", "Callable": "typing", "Iterable": "typing",
    "Enum": "enum", "permutations": "itertools", "combinations": "itertools",
     "sqrt": "math", "floor": "math", "ceil": "math",
    "randint": "random", "shuffle": "random", "sleep": "time", "timedelta": "datetime",
}
BLOCK_RE = re.compile(r"```(python|py|python3)[ \t]*\n(.*?)```", re.S | re.I)


def _defined_and_used(tree: ast.AST):
    defined, used = set(dir(builtins)), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            (used if isinstance(node.ctx, ast.Load) else defined).add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.arg):
            defined.add(node.arg)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                defined.add((a.asname or a.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            defined.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            defined.update(node.names)
    return defined, used


def check_block(code: str):
    """(исправленный код, предупреждение или None)."""
    code = "\n".join(line.rstrip() for line in code.split("\n"))
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return code, f"в коде синтаксическая ошибка (строка {e.lineno})"
    defined, used = _defined_and_used(tree)
    missing = sorted(used - defined)
    add = [f"import {m}" for m in missing if m in STDLIB]
    by_mod: dict = {}
    for n in missing:
        if n in FROM_NAMES and n not in STDLIB:
            by_mod.setdefault(FROM_NAMES[n], []).append(n)
    add += [f"from {mod} import {', '.join(names)}" for mod, names in sorted(by_mod.items())]
    if add:
        code = "\n".join(add) + "\n" + ("\n" if not code.startswith(("import", "from")) else "") + code
    return code, None


def fix_reply(text: str):
    """Чинит все блоки Python в ответе. Возвращает (текст, [предупреждения], был_ли_исправлен)."""
    warnings, changed = [], False

    def repl(m):
        nonlocal changed
        fixed, warn = check_block(m.group(2).rstrip("\n"))
        if warn:
            warnings.append(warn)
        new = f"```{m.group(1)}\n{fixed}\n```"
        if new != m.group(0):
            changed = True
        return new

    out = BLOCK_RE.sub(repl, text)
    return out, warnings, changed

"""Запуск и остановка агентов Claude Code на этой машине. Одинаково работает на главном ПК и на остальных.

Агент это фоновая сессия Claude (claude --bg): она живёт сама и не зависит от пульта.
Папку выбираем по имени проекта из своего списка, путь снаружи не принимается.
Режима без проверок (bypassPermissions) здесь нет намеренно.
"""
import json, os, pathlib, re, shutil, subprocess

import collect as C
import fleet

MODES = ("auto", "acceptEdits", "plan")
MODELS = ("", "opus", "sonnet", "haiku", "fable")  # пусто: модель из настроек Claude на той машине
PROMPT_MAX = 8000
QUIET = 0x08000000 | 0x20  # без окна и с обычным приоритетом: планировщик запускает нас с пониженным
INSTALL = "Claude Code для терминала не установлен"


class Refused(Exception):
    pass


def claude_exe():
    """Только настоящий .exe: в .cmd текст задания попал бы в командную строку Windows."""
    for exe in (shutil.which("claude.exe"), pathlib.Path.home() / ".local" / "bin" / "claude.exe"):
        if exe and os.path.isfile(exe):
            return str(exe)
    return None


def claude(*args, cwd=None, timeout=90):
    exe = claude_exe()
    if not exe:
        raise Refused(INSTALL)
    # ключи этого процесса агенту не нужны: он входит сам, под аккаунтом этой машины
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC", "DESK_", "CONNDECK_"))}
    return subprocess.run([exe, *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=QUIET)


def problem():
    """Почему агента здесь не запустить; None, если всё готово."""
    if not claude_exe():
        return INSTALL
    try:
        x = json.loads(claude("auth", "status", timeout=30).stdout or "{}")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return "Claude Code не отвечает"
    return None if x.get("loggedIn") else "В Claude Code не выполнен вход: нужна команда claude auth login"


def folders():
    try:
        return fleet.folders(C.config())
    except OSError:
        return {}


def reason(text):
    """Ошибка Claude словами."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", text or "").strip()
    if "not trusted" in text.lower():
        return "Claude ещё не доверяет этой папке. Откройте её в Claude на той машине один раз и подтвердите доверие"
    return re.sub(r"\s+", " ", text)[:300] or "Claude не запустил агента и не назвал причину"


def start(x):
    project, prompt, model, mode = (x.get(k) if isinstance(x.get(k), str) else "" for k in ("project", "prompt", "model", "mode"))
    prompt = prompt.replace("\0", "").strip()
    if not prompt:
        raise Refused("Напишите задание")
    if len(prompt) > PROMPT_MAX:
        raise Refused(f"Задание длиннее {PROMPT_MAX} знаков. Положите подробности в файл проекта и сошлитесь на него")
    if model not in MODELS or mode not in MODES:
        raise Refused("Такой модели или такого режима нет в списке")
    folder = folders().get(project)
    if not folder:
        raise Refused(f"На этой машине нет проекта «{project[:80]}»")
    bad = problem()
    if bad:
        raise Refused(bad)
    name = re.sub(r"\s+", " ", prompt)
    name = name if len(name) <= 60 else name[:59].rstrip() + "…"
    # «--» отделяет задание от ключей: текст, начинающийся с дефиса, ключом не станет
    r = claude("--bg", "--name=" + name, "--permission-mode", mode, *(["--model", model] if model else []), "--", prompt, cwd=folder)
    if r.returncode:
        raise Refused(reason(r.stderr or r.stdout))


def stop(job):
    """Фоновую сессию останавливает сам Claude: убитую насильно его служба может поднять снова."""
    if not re.fullmatch(r"[0-9a-f]{6,40}", job):
        raise Refused("Непонятный номер агента")
    r = claude("stop", job, timeout=45)
    if r.returncode:
        raise Refused(reason(r.stderr or r.stdout))


def attach(job):
    """Окно терминала с сессией агента: здесь отвечают на его вопросы."""
    exe = claude_exe()
    if not exe or not re.fullmatch(r"[0-9a-f]{6,40}", job):
        raise Refused(INSTALL if not exe else "Непонятный номер агента")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC", "DESK_", "CONNDECK_"))}
    subprocess.Popen([exe, "attach", job], env=env, cwd=pathlib.Path.home(), creationflags=0x10 | 0x20)  # новое окно


def job_state(job):
    """Чем занят фоновый агент: (состояние, коротко о сделанном). Файл ведёт Claude, его может не быть."""
    try:
        x = json.loads((C.CLAUDE / "jobs" / job / "state.json").read_text(encoding="utf-8"))
        return x.get("state"), x.get("detail") if isinstance(x.get("detail"), str) else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None, None

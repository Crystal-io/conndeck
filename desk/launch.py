"""Агенты Claude Code на этой машине: запуск, остановка, чтение разговора, ответы и разрешения. Одинаково работает на главном ПК и на остальных.

Агент это фоновая сессия Claude (claude --bg): она живёт сама и не зависит от пульта.
Папку выбираем по имени проекта из своего списка, путь снаружи не принимается.
Режима без проверок (bypassPermissions) здесь нет намеренно.
"""
import datetime as dt, glob, json, os, pathlib, re, shutil, subprocess, sys, time

import collect as C
import fleet

MODES = ("auto", "acceptEdits", "plan")
MODELS = ("", "opus", "sonnet", "haiku", "fable")  # пусто: модель из настроек Claude на той машине
PROMPT_MAX = 8000
KEEP_DAYS = 7          # столько дней закончившие агенты остаются в списке
SHOWN, LONG = 40, 6000  # реплик в окне агента и знаков в одной реплике
ASK_MAX = 20000         # вопрос длиннее целиком не показать, поэтому и разрешить его с пульта нельзя
WAIT = 12 * 3600        # секунд агент ждёт решения с пульта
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


def with_asks():
    """Ключи запуска, с которыми вопросы агента приходят на пульт. Claude помнит их и при продолжении разговора."""
    python = pathlib.Path(sys.executable).with_name("python.exe")
    hook = {"type": "command", "command": str(python), "args": ["-X", "utf8", str(pathlib.Path(__file__).with_name("ask.py")), str(asks_folder())], "timeout": WAIT}
    return ["--settings", json.dumps({"hooks": {"PermissionRequest": [{"matcher": "*", "hooks": [hook]}]}}, ensure_ascii=False)]


def start(x, talk=True):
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
    r = claude("--bg", "--name=" + name, "--permission-mode", mode, *(["--model", model] if model else []), *(with_asks() if talk else []), "--", prompt, cwd=folder)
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


# ------------------------------------------------------------------ разговор с агентом

def asks_folder():
    return C.DB.parent / "asks"


def live(session):
    return next((o for o in C.open_sessions() if o["sessionId"] == session), None)


def jobs():
    """Фоновые агенты за последние дни, и закончившие тоже: {сессия: что известно}. Список ведёт сам Claude."""
    out, old = {}, C.iso(C.utcnow() - dt.timedelta(days=KEEP_DAYS))
    for f in glob.glob(str(C.CLAUDE / "jobs" / "*" / "state.json")):
        try:
            x = json.loads(pathlib.Path(f).read_text(encoding="utf-8"))
            job, session, at = os.path.basename(os.path.dirname(f)), x["sessionId"], x.get("updatedAt") or ""
            if at >= old and re.fullmatch(r"[0-9a-f]{6,40}", job) and re.fullmatch(r"[0-9a-f-]{36}", session):
                out[session] = {"job": job, "session": session, "name": x.get("name"), "state": x.get("state"), "at": at[:19] + "Z", "cwd": x.get("cwd")}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
    return out


def find(session):
    x = jobs().get(session) if isinstance(session, str) else None
    if not x:
        raise Refused("Такого агента в списке нет. Читать и отвечать можно только фоновым агентам")
    return x


def plain(text, limit=LONG):
    """Управляющие знаки, которыми можно подменить видимый текст, показываем явно."""
    text = re.sub(r"[\u202a-\u202e\u2066-\u2069\u200e\u200f\x00-\x08\x0b-\x1f\x7f]", "\ufffd", text.replace("\r\n", "\n"))
    return text if len(text) <= limit else text[:limit] + "\n… (показано не всё)"


def step(block):
    """Действие агента одной строкой."""
    x = block.get("input") if isinstance(block.get("input"), dict) else {}
    about = next((x[k] for k in ("description", "command", "file_path", "pattern", "query", "url", "prompt") if isinstance(x.get(k), str)), "")
    return f"{block.get('name')}: {about}"[:200] if about else str(block.get("name"))[:200]


def messages(session):
    """Последние реплики: [{who: you | agent | step, text}]. Служебное и мысли модели не показываем."""
    out = []
    for f in glob.glob(str(C.LOGS / "*" / f"{session}.jsonl")):
        with open(f, "rb") as h:
            h.seek(max(0, os.path.getsize(f) - 3 * 2**20))
            lines = h.read().decode("utf-8", "replace").splitlines()
        for line in lines:
            try:
                x = json.loads(line)
                if x.get("type") not in ("user", "assistant") or x.get("isMeta") or x.get("isSidechain"):
                    continue
                body = x["message"]["content"]
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            for b in [{"type": "text", "text": body}] if isinstance(body, str) else body if isinstance(body, list) else []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "text" and isinstance(b.get("text"), str) and b["text"].strip() and not (x["type"] == "user" and re.match(r"\s*<[a-z-]+>", b["text"])):
                    out.append({"who": "you" if x["type"] == "user" else "agent", "text": plain(b["text"].strip())})
                elif b.get("type") == "tool_use":
                    out.append({"who": "step", "text": plain(step(b))})
    return out[-SHOWN:]


def asks(session=None):
    """Вопросы, на которые агент ждёт решения. Вопрос жив, пока жив процесс, который его задал."""
    out = []
    for f in sorted(glob.glob(str(asks_folder() / "*.json"))):
        try:
            x = json.loads(pathlib.Path(f).read_text(encoding="utf-8"))
            if (session is None or x["session"] == session) and C.alive(x["pid"]) and C.born(x["pid"]) == x["born"] and not pathlib.Path(f).with_suffix(".answer").exists():
                out.append(x)
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return out


def show(x):
    """Вопрос агента в виде для страницы. Всё, что будет разрешено, должно быть видно целиком."""
    i, questions = x["input"], []
    text = lambda k: i[k] if isinstance(i.get(k), str) else ""
    if x["tool"] == "AskUserQuestion":
        title, body = "Агент спрашивает", ""
        for q in i.get("questions") or []:
            questions.append({"question": str(q.get("question"))[:2000], "many": bool(q.get("multiSelect")),
                              "options": [{"label": str(o.get("label"))[:300], "about": str(o.get("description") or "")[:600]} for o in q.get("options") or []]})
    elif x["tool"] == "ExitPlanMode":
        title, body = "План готов, начинать работу?", text("plan")
    elif x["tool"] in ("Bash", "PowerShell"):
        title, body = "Агент хочет выполнить команду", text("command")
    elif x["tool"] == "Write":
        title, body = "Агент хочет записать файл", text("file_path") + "\n\n" + text("content")
    elif x["tool"] == "Edit":
        title, body = "Агент хочет изменить файл", text("file_path") + "\n\nБыло:\n" + text("old_string") + "\n\nСтанет:\n" + text("new_string")
    else:
        title, body = f"Агент хочет выполнить действие {x['tool']}"[:200], json.dumps(i, ensure_ascii=False, indent=2)
    return {"id": x["id"], "tool": x["tool"][:80], "title": title, "text": plain(body, ASK_MAX), "whole": len(body) <= ASK_MAX, "questions": questions, "edits": bool(x.get("edits")), "at": x["at"]}


def read(session):
    """Всё для окна агента."""
    x, o = find(session), live(session)
    return {"state": x["state"], "status": o.get("status") if o else None, "items": messages(session), "asks": [show(a) for a in asks(session)]}


def reply(session, text):
    """Продолжает разговор с закончившим агентом: тот же агент, та же папка и те же права."""
    x, o = find(session), live(session)
    text = text.replace("\0", "").strip() if isinstance(text, str) else ""
    if not text or len(text) > PROMPT_MAX:
        raise Refused("Напишите ответ" if not text else f"Ответ длиннее {PROMPT_MAX} знаков")
    if o and o.get("status") == "waiting":
        raise Refused("Агент ждёт решения по своему вопросу, сначала ответьте на него")
    if o and o.get("status") != "idle":
        raise Refused("Агент ещё работает. Дождитесь, когда он закончит, или остановите его")
    cwd = x["cwd"] if x["cwd"] and os.path.isdir(x["cwd"]) else None
    if not cwd:
        raise Refused("Папки, где работал агент, больше нет")
    if o:
        stop(x["job"])
    for _ in range(3):
        settled(x["job"])
        r = claude("--resume", session, "--bg", "--", text, cwd=cwd)
        if r.returncode:
            raise Refused(reason(r.stderr or r.stdout))
        started = re.search(r"backgrounded\W+([0-9a-f]{6,40})", re.sub(r"\x1b\[[0-9;]*m", "", r.stdout))
        if not started or started[1] == x["job"]:
            return
        # прежняя сессия ещё не закрылась, и Claude завёл копию разговора: убираем её и пробуем снова
        claude("stop", started[1], timeout=45)
        claude("rm", started[1], timeout=45)
    raise Refused("Claude не закрыл прежнюю сессию. Подождите минуту и отправьте ещё раз")


def settled(job):
    """Ждёт, пока Claude закончит с остановленной сессией: команда stop возвращается чуть раньше."""
    for _ in range(20):
        try:
            rows = json.loads(claude("agents", "--json", "--all", timeout=30).stdout or "[]")
        except ValueError:
            rows = []
        if not any(a.get("id") == job and a.get("pid") for a in rows):
            return time.sleep(.5)
        time.sleep(.3)


def decide(x, modes=MODES):
    """Решение по вопросу агента: разрешить или отказать. Разрешаем ровно то, что агент просил."""
    a = next((a for a in asks(x.get("session")) if a["id"] == x.get("ask")), None)
    if not a:
        raise Refused("Этот вопрос уже закрыт")
    text = x["text"].strip()[:PROMPT_MAX] if isinstance(x.get("text"), str) else ""
    if x.get("allow") is not True:
        answer = {"behavior": "deny", "message": "Пользователь отказал" + (f" и написал: {text}" if text else ". Не обходи отказ, предложи другой путь или спроси")}
    else:
        shown = show(a)
        if not shown["whole"]:
            raise Refused("Вопрос слишком длинный и показан не целиком. Ответьте в терминале на той машине")
        answer = {"behavior": "allow", "updatedInput": a["input"]}
        if a["tool"] == "AskUserQuestion":
            given = x.get("answers") if isinstance(x.get("answers"), dict) else {}
            answers = {q["question"]: given.get(q["question"]) for q in a["input"].get("questions") or []}
            if not answers or not all(isinstance(v, str) and v.strip() for v in answers.values()):
                raise Refused("Ответьте на все вопросы агента")
            answer["updatedInput"] = {**a["input"], "answers": {k: v.strip()[:2000] for k, v in answers.items()}}
        elif x.get("edits") is True:
            if not a.get("edits") or "acceptEdits" not in modes:
                raise Refused("Разрешить все правки сразу здесь нельзя")
            answer["updatedPermissions"] = [{"type": "setMode", "mode": "acceptEdits", "destination": "session"}]
    f = asks_folder() / f"{a['id']}.answer"
    draft = f.with_suffix(".tmp")
    draft.write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
    os.replace(draft, f)

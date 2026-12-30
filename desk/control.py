"""Управление: задачи планировщика Windows, процессы и агенты. Всё, что страница умеет менять, находится здесь.

Имя задачи принимается, только если она внесена в agents.json. Процесс определяется номером
вместе со временем рождения и должен быть в свежем списке, поэтому чужой процесс не остановить.
Команды для других машин уходят в очередь hub.py: машина забирает их сама и проверяет ещё раз.
"""
import json, os, pathlib, re, subprocess, threading, time

import collect as C
import hub, launch
from launch import Refused

HIDDEN = 0x08000000
VERBS = {
    "run": "Start-ScheduledTask -TaskName $t",
    "stop": "Stop-ScheduledTask -TaskName $t",
    "pause": "Disable-ScheduledTask -TaskName $t | Out-Null",
    "resume": "Enable-ScheduledTask -TaskName $t | Out-Null",
}
lock = threading.Lock()


def powershell(script, **env):
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script],
                       capture_output=True, timeout=60, creationflags=HIDDEN, env={**os.environ, **env})
    if r.returncode:
        raise Refused(re.sub(r"\s+", " ", r.stderr.decode("utf-8", "replace")).strip()[:300] or "Windows не выполнила команду")
    return r.stdout.decode("utf-8-sig", "replace")


# ------------------------------------------------------------------ планировщик

def task(action, name):
    x = next((x for x in C.config()["automations"] if x["task"] == name), None)
    if not x:
        raise Refused("Такой задачи нет в agents.json")
    script = VERBS[action]
    if x.get("always"):  # постоянная программа: на паузе она не должна продолжать работать
        script += {"pause": "; Stop-ScheduledTask -TaskName $t", "resume": "; Start-ScheduledTask -TaskName $t"}.get(action, "")
    # имя передаём через переменную окружения: в текст команды оно не попадает
    powershell("$ErrorActionPreference='Stop'; $t=$env:DESK_TASK; try{" + script + "}catch{[Console]::Error.WriteLine($_.Exception.Message); exit 1}", DESK_TASK=name)
    con = C.db()
    try:
        C.read_windows(con)
    finally:
        con.close()


# ------------------------------------------------------------------ процессы

PS = r"""ConvertTo-Json -Compress @(Get-CimInstance Win32_Process | Where-Object {$_.CommandLine} | ForEach-Object {
 [pscustomobject]@{pid=$_.ProcessId;parent=$_.ParentProcessId;name=$_.Name;cmd=$_.CommandLine;mb=[int]($_.WorkingSetSize/1MB)
  at=$_.CreationDate.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')}})"""
RUNNERS = {"python.exe", "pythonw.exe", "node.exe", "py.exe", "deno.exe", "bun.exe", "wscript.exe"}
_seen = {"at": 0, "rows": []}


def listening():
    """Какие порты слушает каждый процесс: {номер: {порты}}."""
    out = {}
    r = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, timeout=30, creationflags=HIDDEN)
    for line in r.stdout.decode("ascii", "replace").splitlines():
        x = line.split()
        if len(x) >= 5 and x[2] == "0.0.0.0:0":  # у ждущего порта нет собеседника; слово LISTENING зависит от языка Windows
            out.setdefault(int(x[-1]), set()).add(int(x[1].rsplit(":", 1)[1]))
    return out


def find_script(cmd, roots):
    """Какая программа проекта запущена. Всю строку запуска не показываем: в ней бывают ключи."""
    for root in roots:
        for m in re.finditer(re.escape(root) + r"[\\/]([^\"<>|*?]*?\.(?:pyw?|m?js|cjs|ts|cmd|vbs|exe))(?=[\"\s]|$)", cmd, re.I):
            if not re.search(r"[\\/](python\w*|node)\.exe$", m[0], re.I):
                return m[0]
    return None


def processes():
    """Программы из папок проектов. Дочерние процессы сворачиваем в родителя."""
    with lock:
        if time.time() - _seen["at"] < 10:
            return _seen["rows"]
        cfg = C.config()
        roots = cfg["project_roots"] + [p["folder"] for p in cfg["projects"]]
        every = {p["pid"]: p for p in json.loads(powershell(PS) or "[]")}
        mine, busy = {}, listening()
        for pid, p in every.items():
            script = find_script(p["cmd"], roots) if p["name"].lower() in RUNNERS else None
            if script:
                mine[pid] = {**p, "script": script}
        rows = []
        for pid, p in mine.items():
            kids = [q for q in mine.values() if q["parent"] == pid]
            if p["parent"] in mine:
                continue
            todo, ports, mb = list(kids), set(busy.get(pid, ())), p["mb"]
            while todo:
                q = todo.pop()
                ports |= busy.get(q["pid"], set())
                mb += q["mb"]
                todo += [x for x in mine.values() if x["parent"] == q["pid"]]
            when = C.born(pid)
            if when:
                rows.append({"key": f"{pid}:{when}", "pid": pid, "script": p["script"], "started": p["at"], "mb": mb, "ports": sorted(ports), "self": pid == os.getpid()})
        _seen.update(at=time.time(), rows=rows)
        return rows


def sessions():
    out = []
    for o in C.open_sessions():
        when = C.born(o["pid"])
        if when and str(o.get("procStart") or when) == when:
            out.append({"key": f"{o['pid']}:{when}", "pid": o["pid"], "session": o["sessionId"], "host": o.get("hostSessionId"), "cwd": o.get("cwd"), "name": o.get("name"), "role": o.get("agent"),
                        "status": o.get("status"), "waiting": o.get("waitingFor"), "started": o.get("startedAt"), "from": o.get("entrypoint"), "job": o.get("jobId")})
    return out


def launcher(x):
    """Программа из agents.json, которая сама ведёт эту сессию: отвечать на вопросы нужно в ней."""
    rows = C.config().get("launchers") or []
    path = C.program(x["pid"]) if rows and not x["host"] and not x["job"] else None
    return next((r for r in rows if path and C.inside(path, r["folder"])), None)


def open_launcher(session):
    x = next((s for s in sessions() if s["session"] == session), None)
    r = launcher(x) if x else None
    if not r:
        raise Refused("Эта сессия уже закрыта" if not x else "Программа этой сессии не указана в agents.json")
    if not os.path.isfile(r["open"]):
        raise Refused(f"Нет файла {r['open']}")
    os.startfile(r["open"], cwd=os.path.dirname(r["open"]))
    return r["name"]


def kill(key):
    mine = {s["key"]: s for s in sessions()}
    if key in mine and mine[key]["job"]:
        return launch.stop(mine[key]["job"])
    if key not in mine and key not in {p["key"] for p in processes() if not p["self"]}:
        raise Refused("Этого процесса уже нет, обновите страницу")
    pid, when = key.split(":")
    if C.born(pid) != when:
        raise Refused("Процесс уже закончился")
    r = subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], capture_output=True, timeout=30, creationflags=HIDDEN)
    _seen["at"] = 0
    if r.returncode and C.born(pid) == when and C.alive(pid):
        raise Refused("Windows не дала остановить процесс")


# ------------------------------------------------------------------ агенты

def end(session):
    """Останавливает сессию по её номеру: так просит главный ПК, чужих номеров процессов он не знает."""
    x = next((s for s in sessions() if s["session"] == session), None)
    if not x:
        raise Refused("Эта сессия уже закрыта")
    kill(x["key"])


def attach(session):
    x = next((s for s in sessions() if s["session"] == session and s["job"]), None)
    if not x:
        raise Refused("Этот агент уже закрыт")
    launch.attach(x["job"])


AGENT = {"start": launch.start, "end": lambda x: end(x.get("session")), "reply": lambda x: launch.reply(x.get("session"), x.get("text")), "decide": launch.decide}
FIELDS = {"start": ("project", "prompt", "model", "mode"), "end": ("session",), "reply": ("session", "text"), "decide": ("session", "ask", "allow", "text", "answers", "edits"), "read": ("session",)}


def remote(machine, action, x):
    """Просит другую машину; возвращает то, что она прислала в ответ."""
    error, result = hub.order(str(machine), {"action": action, **{k: x.get(k) for k in FIELDS[action]}})
    if error:
        raise Refused(error)
    return result


def talk(x):
    """Разговор с агентом для открытого окна. Нигде не сохраняется, в журнал не пишется."""
    try:
        return remote(x["machine"], "read", x) or {} if x.get("machine") else launch.read(x.get("session"))
    except Refused as e:
        return {"error": str(e)}


def agent(action, text):
    """Команда агенту здесь или на другой машине. Возвращает подпись для журнала, тексты в неё не входят."""
    try:
        x = json.loads(text)
        machine, label = x.get("machine"), str(x.get("project" if action == "start" else "name") or "")[:120]
    except (ValueError, AttributeError):
        raise Refused("Непонятная команда") from None
    label = f"{machine or 'этот компьютер'}: {label}"
    try:
        if machine:
            remote(machine, action, x)
        else:
            AGENT[action](x)
    except Refused as e:
        return label, str(e)
    return label, None


# ------------------------------------------------------------------ вход

def act(action, target):
    """Выполняет действие и записывает его в журнал. Возвращает текст ошибки или None."""
    error = None
    try:
        if action in VERBS:
            task(action, target)
        elif action == "kill":
            kill(target)
        elif action in AGENT:
            target, error = agent(action, target)
        elif action == "attach":
            attach(target)
        elif action == "open":
            target = open_launcher(target)
        else:
            raise Refused("Неизвестное действие")
    except Refused as e:
        error = str(e)
    except (OSError, subprocess.TimeoutExpired) as e:
        error = f"{type(e).__name__}: {e}"
        if action in AGENT:
            target, error = "агент", "Claude не ответил вовремя. Посмотрите в списке сессий, запустился ли агент" if isinstance(e, subprocess.TimeoutExpired) else error
    con = C.db()
    con.execute("INSERT INTO actions VALUES(?,?,?,?,?)", (C.iso(C.utcnow()), action, target[:200], error is None, error))
    con.commit()
    con.close()
    return error

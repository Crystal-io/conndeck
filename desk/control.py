"""Управление: задачи планировщика Windows и процессы. Всё, что страница умеет менять, находится здесь.

Имя задачи принимается, только если она внесена в agents.json. Процесс определяется номером
вместе со временем рождения и должен быть в свежем списке, поэтому чужой процесс не остановить.
"""
import json, os, pathlib, re, subprocess, threading, time

import collect as C

HIDDEN = 0x08000000
VERBS = {
    "run": "Start-ScheduledTask -TaskName $t",
    "stop": "Stop-ScheduledTask -TaskName $t",
    "pause": "Disable-ScheduledTask -TaskName $t | Out-Null",
    "resume": "Enable-ScheduledTask -TaskName $t | Out-Null",
}
lock = threading.Lock()


class Refused(Exception):
    pass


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
            out.append({"key": f"{o['pid']}:{when}", "session": o["sessionId"], "host": o.get("hostSessionId"), "cwd": o.get("cwd"), "name": o.get("name"), "role": o.get("agent"),
                        "status": o.get("status"), "waiting": o.get("waitingFor"), "started": o.get("startedAt"), "from": o.get("entrypoint")})
    return out


def kill(key):
    known = {s["key"] for s in sessions()} | {p["key"] for p in processes() if not p["self"]}
    if key not in known:
        raise Refused("Этого процесса уже нет, обновите страницу")
    pid, when = key.split(":")
    if C.born(pid) != when:
        raise Refused("Процесс уже закончился")
    r = subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], capture_output=True, timeout=30, creationflags=HIDDEN)
    _seen["at"] = 0
    if r.returncode and C.born(pid) == when and C.alive(pid):
        raise Refused("Windows не дала остановить процесс")


# ------------------------------------------------------------------ вход

def act(action, target):
    """Выполняет действие и записывает его в журнал. Возвращает текст ошибки или None."""
    error = None
    try:
        if action in VERBS:
            task(action, target)
        elif action == "kill":
            kill(target)
        else:
            raise Refused("Неизвестное действие")
    except Refused as e:
        error = str(e)
    except (OSError, subprocess.TimeoutExpired) as e:
        error = f"{type(e).__name__}: {e}"
    con = C.db()
    con.execute("INSERT INTO actions VALUES(?,?,?,?,?)", (C.iso(C.utcnow()), action, target[:200], error is None, error))
    con.commit()
    con.close()
    return error

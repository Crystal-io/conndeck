"""Сбор данных о запусках агентов в data/desk.db.

Все источники открываются только на чтение: журналы и служебные файлы Claude,
планировщик Windows, состояние заданий на чужих серверах (раздел remote в agents.json). Текст переписки не сохраняется: только время, модель, токены, текст ошибки
и начало первого сообщения у запусков без окна (по нему узнаём агента).

  python -X utf8 desk/collect.py          один проход
"""
import ctypes, datetime as dt, glob, importlib.util, json, os, pathlib, re, shutil, sqlite3, subprocess, sys, time, urllib.error, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
DB = pathlib.Path(os.environ.get("DESK_DB") or ROOT / "data" / "desk.db")
SETTINGS = pathlib.Path(os.environ.get("CONNDECK_SETTINGS") or ROOT / "my")  # личное: в этот репозиторий не попадает
CLAUDE = pathlib.Path.home() / ".claude"
LOGS = CLAUDE / "projects"
APP_DIRS = [os.path.expandvars(r"%LOCALAPPDATA%\Claude-Data\claude_*"), os.path.expandvars(r"%APPDATA%\Claude")]
KEEP_DAYS = 45          # журналы, которые не менялись дольше, не читаем
LOGS_VERSION = "3"      # поменять, если из журналов нужно достать что-то новое: они перечитаются целиком
RUN_GRACE_MIN = 45      # насколько запуск может опоздать, прежде чем считать его пропущенным

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, offset INTEGER, session TEXT);
CREATE TABLE IF NOT EXISTS sessions(
  id TEXT PRIMARY KEY, cwd TEXT, entrypoint TEXT, prompt_head TEXT,
  started TEXT, last TEXT, last_stop TEXT, error TEXT, reported_usd REAL, is_copy INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages(
  id TEXT PRIMARY KEY, session TEXT, ts TEXT, model TEXT, input INTEGER, cw5 INTEGER, cw1h INTEGER,
  cache_read INTEGER, output INTEGER, searches INTEGER, fast INTEGER, is_copy INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS m_session ON messages(session);
CREATE INDEX IF NOT EXISTS m_ts ON messages(ts);
CREATE TABLE IF NOT EXISTS runs(
  agent TEXT, key TEXT, started TEXT, finished TEXT, status TEXT, note TEXT, session TEXT,
  result_file TEXT, PRIMARY KEY(agent, key));
CREATE TABLE IF NOT EXISTS app_sessions(cli_id TEXT PRIMARY KEY, local_id TEXT, task_id TEXT, title TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS win_tasks(
  name TEXT PRIMARY KEY, state TEXT, last TEXT, result INTEGER, next TEXT, action TEXT, seen TEXT);
CREATE TABLE IF NOT EXISTS remote_jobs(
  source TEXT, job TEXT, label TEXT, status TEXT, note TEXT, last TEXT, seen TEXT, PRIMARY KEY(source, job));
CREATE TABLE IF NOT EXISTS remote_fails(source TEXT, job TEXT, at TEXT, note TEXT, PRIMARY KEY(source, job, at));
CREATE TABLE IF NOT EXISTS subagents(
  id TEXT PRIMARY KEY, session TEXT, type TEXT, task TEXT, model TEXT, started TEXT, last TEXT, last_stop TEXT);
CREATE TABLE IF NOT EXISTS skill_uses(id TEXT PRIMARY KEY, session TEXT, ts TEXT, name TEXT);
CREATE TABLE IF NOT EXISTS actions(at TEXT, action TEXT, target TEXT, ok INTEGER, note TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS session_machine(id TEXT PRIMARY KEY, machine TEXT, project TEXT);
CREATE TABLE IF NOT EXISTS machines(name TEXT PRIMARY KEY, seen TEXT, skew INTEGER, snapshot TEXT);
"""


def db():
    DB.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def settings(name):
    """Файл из личной папки; {}, если его ещё нет."""
    path = SETTINGS / name
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}


def config():
    return {"project_roots": [], "projects": [], "agents": [], "automations": [], "remote": [], "not_agents": [], "copied_logs": [], "launchers": [], **settings("agents.json")}


def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def norm(p):
    return os.path.normcase(os.path.normpath(p)) if p else ""


def inside(path, folder):
    p, f = norm(path), norm(folder)
    return p == f or p.startswith(f + os.sep)


# ------------------------------------------------------------------ журналы Claude

def read_log(con, path, is_copy):
    """Дочитывает журнал с места, где остановились в прошлый раз."""
    size = os.path.getsize(path)
    row = con.execute("SELECT offset FROM files WHERE path=?", (path,)).fetchone()
    offset = row["offset"] if row else 0
    if size == offset:
        return False
    if size < offset:
        offset = 0  # файл переписали заново
    rel = pathlib.Path(path).relative_to(LOGS).parts
    session, sub = (rel[1], True) if len(rel) > 2 else (pathlib.Path(path).stem, False)

    msgs, s, sa, skills, end = {}, {}, {}, [], offset
    with open(path, "rb") as f:
        f.seek(offset)
        for line in f:
            if not line.endswith(b"\n"):
                break  # строка ещё пишется, вернёмся к ней в следующий раз
            end += len(line)
            if not any(k in line for k in (b'"type":"assistant"', b'"type":"cost-state"')) and (sub or b'"type":"user"' not in line):
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            kind, m = o.get("type"), o.get("message") or {}
            if kind == "cost-state":
                if not sub:
                    s["reported_usd"] = o.get("totalCostUSD")
                continue
            if kind not in ("user", "assistant"):
                continue
            if is_copy and o.get("entrypoint") == "sdk-cli":
                is_copy = 1  # в папке из copied_logs бывают и копии чужих сессий (2), и собственные запуски программы (1)
            ts = o.get("timestamp") or ""
            if not sub:
                if "cwd" not in s:
                    s.update(cwd=o.get("cwd"), entrypoint=o.get("entrypoint"), started=ts)
                    c = m.get("content")
                    if kind == "user" and o.get("entrypoint") not in (None, "claude-desktop"):
                        text = c if isinstance(c, str) else " ".join(x.get("text", "") for x in c or [] if isinstance(x, dict))
                        s["prompt_head"] = " ".join(text[:200].split())[:90]
                s["last"] = max(s.get("last", ""), ts)
            elif ts:
                sa.setdefault("started", ts)
                sa["last"] = ts
            if kind == "user":
                if not sub:  # пришёл результат инструмента: если ответа модели дальше нет, запуск не закончен
                    s["last_stop"], s["error"] = "user", None
                continue
            for x in m.get("content") or []:
                if isinstance(x, dict) and x.get("type") == "tool_use" and x.get("name") == "Skill" and (x.get("input") or {}).get("skill"):
                    skills.append((x["id"], session, ts, x["input"]["skill"]))
            if sub:
                sa.update(last_stop=m.get("stop_reason") or "", model=m.get("model") or "")
                # субагент, сдавший отчёт через SubagentHandback, закончил, хотя последний шаг записан как вызов инструмента
                if any(isinstance(x, dict) and x.get("name") == "SubagentHandback" for x in m.get("content") or []):
                    sa["last_stop"] = "end_turn"
            if m.get("model") == "<synthetic>" or o.get("isApiErrorMessage"):
                if not sub:
                    text = " ".join(x.get("text", "") for x in m.get("content") or [] if isinstance(x, dict))
                    s["last_stop"], s["error"] = "error", " ".join(text.split())[:300]
                continue
            if not sub:
                s["last_stop"], s["error"] = m.get("stop_reason") or "", None
            u = m.get("usage")
            if not u or not m.get("id"):
                continue
            cc = u.get("cache_creation") or {}
            w = u.get("cache_creation_input_tokens") or 0
            h = cc.get("ephemeral_1h_input_tokens") or 0
            new = [u.get("input_tokens") or 0, w - h, h, u.get("cache_read_input_tokens") or 0, u.get("output_tokens") or 0,
                   (u.get("server_tool_use") or {}).get("web_search_requests") or 0]
            old = msgs.get(m["id"])  # один ответ пишется несколькими строками
            msgs[m["id"]] = (ts if not old else old[0], m.get("model"),
                             new if not old else [max(a, b) for a, b in zip(old[2], new)], int(u.get("speed") == "fast"))

    for mid, (ts, model, n, fast) in msgs.items():
        # одно сообщение бывает в нескольких журналах: оно остаётся за самым надёжным, 0 лучше 1, 1 лучше 2
        con.execute("""INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(id) DO UPDATE SET
            session=CASE WHEN excluded.is_copy<is_copy THEN excluded.session ELSE session END,
            is_copy=MIN(is_copy, excluded.is_copy),
            input=MAX(input,excluded.input), cw5=MAX(cw5,excluded.cw5), cw1h=MAX(cw1h,excluded.cw1h),
            cache_read=MAX(cache_read,excluded.cache_read), output=MAX(output,excluded.output),
            searches=MAX(searches,excluded.searches)""",
                    (mid, session, ts, model, *n[:5], n[5], fast, is_copy))
    con.executemany("INSERT OR IGNORE INTO skill_uses VALUES(?,?,?,?)", skills)
    if sa and not is_copy:
        save_subagent(con, path, session, sa)
    if s and not sub:
        con.execute("INSERT OR IGNORE INTO sessions(id,is_copy) VALUES(?,?)", (session, is_copy))
        first = {k: s[k] for k in ("cwd", "entrypoint", "prompt_head", "started") if s.get(k)}
        for k, v in first.items():
            con.execute(f"UPDATE sessions SET {k}=COALESCE({k},?) WHERE id=?", (v, session))
        for k in ("last", "last_stop", "reported_usd"):
            if s.get(k) is not None:
                con.execute(f"UPDATE sessions SET {k}=? WHERE id=?", (s[k], session))
        if "last_stop" in s:
            con.execute("UPDATE sessions SET error=? WHERE id=?", (s.get("error"), session))
    con.execute("INSERT OR REPLACE INTO files VALUES(?,?,?)", (path, end, session))
    con.commit()
    return True


def save_subagent(con, path, session, sa):
    """Чем занят субагент, написано в соседнем файле .meta.json."""
    try:
        meta = json.loads(pathlib.Path(path).with_suffix(".meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    sid = pathlib.Path(path).stem
    con.execute("INSERT OR IGNORE INTO subagents(id,session,started) VALUES(?,?,?)", (sid, session, sa["started"]))
    con.execute("UPDATE subagents SET type=COALESCE(?,type), task=COALESCE(?,task), model=COALESCE(?,model), last=?, last_stop=COALESCE(?,last_stop) WHERE id=?",
                (meta.get("agentType"), (meta.get("description") or "")[:120] or None, sa.get("model"), sa["last"], sa.get("last_stop"), sid))


def read_logs(con, cfg):
    if (con.execute("SELECT value FROM meta WHERE key='logs_version'").fetchone() or [""])[0] != LOGS_VERSION:
        con.execute("DELETE FROM files")  # только отметки «докуда прочитано»: накопленные данные остаются
        con.execute("INSERT OR REPLACE INTO meta VALUES('logs_version',?)", (LOGS_VERSION,))
        con.commit()
    copies, floor = set(cfg.get("copied_logs", [])), time.time() - KEEP_DAYS * 86400
    todo = []
    for path in glob.iglob(str(LOGS / "**" / "*.jsonl"), recursive=True):
        try:
            if os.path.getmtime(path) >= floor:
                todo.append((pathlib.Path(path).relative_to(LOGS).parts[0] in copies, path))
        except OSError:
            pass
    n = 0
    for is_copy, path in sorted(todo):
        try:
            n += read_log(con, path, 2 if is_copy else 0)
        except OSError:
            pass  # файл занят или удалён, попробуем в следующий раз
    return n


# ------------------------------------------------------------------ приложение Claude

def alive(pid):
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, int(pid))
    if not h:
        return False
    code = ctypes.c_ulong()
    k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
    k.CloseHandle(ctypes.c_void_p(h))
    return code.value == 259


def born(pid):
    """Время рождения процесса: вместе с номером однозначно его определяет, номера Windows выдаёт повторно."""
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, int(pid))
    if not h:
        return None
    t = [ctypes.c_ulonglong() for _ in range(4)]
    ok = k.GetProcessTimes(ctypes.c_void_p(h), *map(ctypes.byref, t))
    k.CloseHandle(ctypes.c_void_p(h))
    return str(t[0].value) if ok else None


def program(pid):
    """Полный путь программы процесса."""
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, int(pid))
    if not h:
        return None
    size, path = ctypes.c_ulong(32768), ctypes.create_unicode_buffer(32768)
    ok = k.QueryFullProcessImageNameW(ctypes.c_void_p(h), 0, path, ctypes.byref(size))
    k.CloseHandle(ctypes.c_void_p(h))
    return path.value if ok else None


def open_sessions():
    """Открытые сессии Claude, как их видит он сам."""
    out = []
    for f in glob.glob(str(CLAUDE / "sessions" / "*.json")):
        try:
            o = json.loads(pathlib.Path(f).read_text(encoding="utf-8"))
            if alive(o["pid"]) and o["sessionId"]:
                out.append(o)
        except (OSError, ValueError, KeyError):
            pass
    return out


def live_sessions():
    """Кто работает прямо сейчас: {сессия: (busy | waiting | idle, чего ждёт)}."""
    return {o["sessionId"]: (o.get("status"), o.get("waitingFor")) for o in open_sessions()}


_app_seen = {}


def read_app(con):
    """Связь сессий с задачами приложения и сами задачи с расписанием."""
    tasks = {}
    for base in APP_DIRS:
        for f in glob.glob(base + r"\claude-code-sessions\*\*\local_*.json"):
            try:
                mt = os.path.getmtime(f)
                if _app_seen.get(f) == mt:
                    continue
                o = json.loads(pathlib.Path(f).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            _app_seen[f] = mt
            if o.get("scheduledTaskId") and o.get("cliSessionId"):
                created = iso(dt.datetime.fromtimestamp(o["createdAt"] / 1000, dt.timezone.utc))
                con.execute("INSERT OR REPLACE INTO app_sessions VALUES(?,?,?,?,?)",
                            (o["cliSessionId"], o["sessionId"], o["scheduledTaskId"], o.get("title"), created))
        for f in glob.glob(base + r"\claude-code-sessions\*\*\scheduled-tasks.json"):
            try:
                for t in json.loads(pathlib.Path(f).read_text(encoding="utf-8")).get("scheduledTasks", []):
                    tasks[t["id"]] = {k: t.get(k) for k in ("id", "displayName", "cronExpression", "fireAt", "enabled", "cwd", "createdAt", "changedByClaudeAt")}
            except (OSError, ValueError):
                pass
    con.execute("INSERT OR REPLACE INTO meta VALUES('app_tasks',?)", (json.dumps(tasks, ensure_ascii=False),))
    con.commit()
    return tasks


def plan_limits():
    """Последний замер лимитов подписки, который приложение записало для себя."""
    best = None
    for base in APP_DIRS:
        for f in glob.glob(base + r"\plan-usage-history.json"):
            try:
                x = json.loads(pathlib.Path(f).read_text(encoding="utf-8"))["samples"][-1]
                if not best or x["t"] > best["t"]:
                    best = x
            except (OSError, ValueError, KeyError, IndexError):
                pass
    if not best:
        return None
    return {"at": iso(dt.datetime.fromtimestamp(best["t"] / 1000, dt.timezone.utc)),
            "five_hour": best["u"].get("fh"), "week": best["u"].get("sd")}


# Живые лимиты: команда /usage самого Claude Code. Модель она не вызывает и лимит не тратит.
USAGE_LINE = re.compile(r"Current (session|week \(([^)]+)\)): (\d+)% used(?:[^\n]*?resets ([^(\n]+))?")


def reset_time(text, now):
    """'Dec 31, 4pm' или '5:30pm' по часам этого компьютера. Непонятное не угадываем."""
    m = re.fullmatch(r"(?:([A-Z][a-z]{2}) (\d{1,2}),? (?:at )?)?(\d{1,2})(?::(\d\d))?([ap]m)", (text or "").strip())
    if not m:
        return None
    month, day, hour, minute, half = m.groups()
    local = now.astimezone().replace(tzinfo=None)
    at = local.replace(hour=int(hour) % 12 + (12 if half == "pm" else 0), minute=int(minute or 0), second=0, microsecond=0)
    if month:
        at = at.replace(month="Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split().index(month) + 1, day=int(day))
        if at < local - dt.timedelta(days=1):
            at = at.replace(year=at.year + 1)
    elif at < local:
        at += dt.timedelta(days=1)
    return iso(at.astimezone(dt.timezone.utc))


def parse_usage(text, now):
    out = {"at": iso(now), "five_hour": None, "week": None, "five_hour_reset": None, "week_reset": None, "models": []}
    for kind, name, used, reset in USAGE_LINE.findall(text):
        if kind == "session":
            out["five_hour"], out["five_hour_reset"] = int(used), reset_time(reset, now)
        elif name == "all models":
            out["week"], out["week_reset"] = int(used), reset_time(reset, now)
        else:
            out["models"].append({"name": name, "used": int(used), "reset": reset_time(reset, now)})
    return out if out["five_hour"] is not None or out["week"] is not None else None


def read_usage(con):
    exe = shutil.which("claude") or str(pathlib.Path.home() / ".local" / "bin" / "claude.exe")
    if not os.path.isfile(exe):
        return  # без Claude Code в командной строке остаются замеры приложения
    DB.parent.mkdir(exist_ok=True)
    r = subprocess.run([exe, "-p", "/usage", "--output-format", "json", "--no-session-persistence", "--safe-mode"], stdin=subprocess.DEVNULL,
                       capture_output=True, encoding="utf-8", errors="replace", timeout=180, cwd=DB.parent, creationflags=subprocess.CREATE_NO_WINDOW)
    answer = json.loads(r.stdout or "{}")
    found = answer.get("local_command") == "usage" and parse_usage(answer.get("result") or "", utcnow())
    if not found:
        raise RuntimeError("Claude Code не показал лимиты, на странице последний замер")
    con.execute("INSERT OR REPLACE INTO meta VALUES('live_limits',?)", (json.dumps(found, ensure_ascii=False),))
    con.commit()


# ------------------------------------------------------------------ расписание cron

def cron_field(text, lo, hi):
    out = set()
    for part in text.split(","):
        rng, _, step = part.partition("/")
        a, b = (lo, hi) if rng == "*" else (int(rng.split("-")[0]), int(rng.split("-")[-1]))
        if step and "-" not in rng and rng != "*":
            b = hi
        out.update(range(a, b + 1, int(step or 1)))
    return out


def cron_near(expr, now, back):
    """Ближайшее время по расписанию: прошлое (back) или будущее. Время местное."""
    m, h, dom, mon, dow = expr.split()
    M, H, D, N = cron_field(m, 0, 59), cron_field(h, 0, 23), cron_field(dom, 1, 31), cron_field(mon, 1, 12)
    W = {x % 7 for x in cron_field(dow, 0, 7)}
    day = now.date()
    for _ in range(400):
        wd = (day.weekday() + 1) % 7
        ok = (day.day in D and wd in W) if "*" in (dom[0], dow[0]) else (day.day in D or wd in W)
        if ok and day.month in N:
            for hh in sorted(H, reverse=back):
                for mm in sorted(M, reverse=back):
                    t = dt.datetime.combine(day, dt.time(hh, mm)).astimezone()
                    if (t <= now) if back else (t > now):
                        return t
        day += dt.timedelta(days=-1 if back else 1)
    return None


# ------------------------------------------------------------------ запуски агентов

def session_status(s, live):
    st, what = live.get(s["id"], (None, None))
    if st == "waiting":
        return "waiting", "Ждёт разрешения в приложении Claude" if what == "permission prompt" else "Ждёт вашего ответа в приложении Claude"
    if st == "busy":
        return "running", None
    if s["last_stop"] == "error":
        return "error", s["error"]
    if s["last_stop"] in ("end_turn", "stop_sequence"):
        return "ok", None
    last = parse(s["last"])
    if last and utcnow() - last < dt.timedelta(minutes=10):
        return "running", None
    return "error", "Прервался, не дойдя до конца"


def save_run(con, agent, key, started, finished, status, note, session, result=None):
    con.execute("INSERT OR REPLACE INTO runs VALUES(?,?,?,?,?,?,?,?)",
                (agent, key, started, finished, status, note, session, result))


def runs_app_task(con, a, live):
    for x in con.execute("SELECT * FROM app_sessions WHERE task_id=?", (a["source"]["task_id"],)).fetchall():
        s = con.execute("SELECT * FROM sessions WHERE id=?", (x["cli_id"],)).fetchone()
        if not s:
            continue
        status, note = session_status(s, live)
        result = None
        if a.get("result_file"):
            days = {parse(t).astimezone().strftime("%Y-%m-%d") for t in (x["created"], s["last"]) if t}
            result = next((p for d in sorted(days) if os.path.exists(p := a["result_file"].replace("{date}", d))), None)
            if status == "ok" and not result:
                status, note = "error", "Закончил, но файла с результатом нет"
        done = None if status in ("running", "waiting") else s["last"]
        save_run(con, a["id"], x["cli_id"], x["created"], done, status, note, x["cli_id"], result)


def match_logs(con, src):
    out = []
    # агенты из agents.json работают на этом компьютере, чужие сессии с таким же путём к ним не относим
    for s in con.execute("SELECT * FROM sessions WHERE is_copy=0 AND prompt_head IS NOT NULL AND id NOT IN (SELECT id FROM session_machine)").fetchall():
        if not inside(s["cwd"], src["folder"]) or (src.get("entrypoint") and s["entrypoint"] != src["entrypoint"]):
            continue
        if src.get("prompt_starts") and not s["prompt_head"].startswith(src["prompt_starts"]):
            continue
        if src.get("prompt_contains") and src["prompt_contains"] not in s["prompt_head"]:
            continue
        out.append(s)
    return out


def runs_logs(con, a, live):
    for s in match_logs(con, a["source"]):
        status, note = session_status(s, live)
        save_run(con, a["id"], s["id"], s["started"], None if status in ("running", "waiting") else s["last"], status, note, s["id"])


SOURCES = {"app_task": runs_app_task, "logs": runs_logs}


def sources():
    """Встроенные источники и свои из sources.py личной папки: SOURCES = {тип: функция(con, агент, live)}."""
    path = SETTINGS / "sources.py"
    if not path.exists():
        return SOURCES
    spec = importlib.util.spec_from_file_location("conndeck_sources", path)
    own = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(own)
    return {**SOURCES, **own.SOURCES}


# ------------------------------------------------------------------ планировщик Windows

PS = r"""[Console]::OutputEncoding=[Text.Encoding]::UTF8
$u={param($d) if($d -and $d.Year -gt 2000){$d.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')}}
@(Get-ScheduledTask | Where-Object {$_.TaskPath -notlike '\Microsoft*'} | ForEach-Object {
 $i=$_|Get-ScheduledTaskInfo
 [pscustomobject]@{name=$_.TaskName;state="$($_.State)";last=[string](& $u $i.LastRunTime);result=[int64]$i.LastTaskResult;next=[string](& $u $i.NextRunTime)
  action=(@($_.Actions|ForEach-Object{"$($_.Execute) $($_.Arguments)"}) -join ' | ')}}) | ConvertTo-Json -Compress"""


def read_windows(con):
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS], capture_output=True, timeout=90, creationflags=0x08000000)
    rows = json.loads(r.stdout.decode("utf-8-sig", "replace") or "[]")
    con.execute("DELETE FROM win_tasks")
    for t in rows if isinstance(rows, list) else [rows]:
        con.execute("INSERT OR REPLACE INTO win_tasks VALUES(?,?,?,?,?,?,?)",
                    (t["name"], t["state"], t["last"] or None, t["result"], t["next"] or None, t["action"], iso(utcnow())))
    con.commit()


# ------------------------------------------------------------------ задания на чужих серверах

def lasting(minutes):
    h, m = divmod(int(minutes), 60)
    return f"{int(minutes)} мин" if minutes < 120 else f"{h} ч" + (f" {m} мин" if m else "") if h < 48 else f"{h // 24} дн."


def remote_status(j, now):
    if not j["last_run_at"]:
        return "off", j["idle"] or "Ещё ни разу не запускалось"
    age = (now - parse(j["last_run_at"])).total_seconds() / 60
    if age > j["max_gap_minutes"]:
        return "late", f"Нет отметки о работе уже {lasting(age)}, обычно не дольше {lasting(j['max_gap_minutes'])}"
    if not j["ok"]:
        return "error", j["error"] or "Последний запуск закончился ошибкой"
    return ("off", j["idle"]) if j["idle"] else ("ok", None)


def read_remote(con, r):
    """Спрашивает у сервера состояние заданий. Без файла с ключом источник считается ещё не подключённым."""
    key = ROOT / r["key_file"]
    if not key.exists():
        return
    try:
        q = urllib.request.Request(r["url"], headers={"X-Desk-Key": key.read_text(encoding="utf-8").strip()})
        with urllib.request.urlopen(q, timeout=15) as f:
            data = json.load(f)
    except urllib.error.HTTPError as e:
        raise RuntimeError({401: "ключ не подошёл", 404: "такого адреса на сервере нет"}.get(e.code, f"сервер ответил кодом {e.code}")) from None
    except OSError as e:
        raise RuntimeError(f"нет связи ({getattr(e, 'reason', e)})") from None
    now = parse(data["now"])  # часы сервера, чтобы не зависеть от часов компьютера
    was = {x["job"]: x["status"] for x in con.execute("SELECT job,status FROM remote_jobs WHERE source=?", (r["id"],))}
    con.execute("DELETE FROM remote_jobs WHERE source=?", (r["id"],))
    for j in data["jobs"]:
        status, note = remote_status(j, now)
        last = iso(parse(j["last_run_at"])) if j["last_run_at"] else None
        con.execute("INSERT INTO remote_jobs VALUES(?,?,?,?,?,?,?)", (r["id"], j["name"], j["label"], status, note, last, iso(now)))
        if status in ("error", "late") and was.get(j["name"]) not in ("error", "late"):  # одна запись на сбой, а не на каждый опрос
            con.execute("INSERT OR IGNORE INTO remote_fails VALUES(?,?,?,?)", (r["id"], j["name"], iso(now), note))


# ------------------------------------------------------------------ проекты, скиллы, модели и стек

def read_fleet(con, cfg):
    import fleet
    con.execute("INSERT OR REPLACE INTO meta VALUES('fleet',?)", (json.dumps(fleet.scan(cfg), ensure_ascii=False),))


# ------------------------------------------------------------------ копии базы

def backup(cfg):
    """Раз в сутки копирует базу и оставляет последние копии: старые журналы Claude удаляет, история есть только здесь."""
    x = cfg.get("backup", {})
    folder = pathlib.Path(x.get("folder") or DB.parent / "backups")
    target = folder / f"desk-{dt.date.today():%Y-%m-%d}.db"
    if target.exists():
        return
    folder.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".part")
    part.unlink(missing_ok=True)
    src, dst = db(), sqlite3.connect(part)
    try:
        src.backup(dst)
        if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("копия получилась повреждённой")
    finally:
        src.close(), dst.close()
    part.replace(target)
    for old in sorted(folder.glob("desk-????-??-??.db"))[:-max(int(x.get("keep", 7)), 1)]:
        old.unlink()


# ------------------------------------------------------------------ один проход

def collect(slow=True):
    """slow: ещё и планировщик Windows с чужими серверами, их опрашиваем реже."""
    con, cfg, problems, slow_problems = db(), config(), [], []

    def step(name, fn, bad=problems):
        try:
            fn()
            con.commit()
        except Exception as e:  # один сломанный источник не должен гасить остальные
            con.rollback()
            bad.append(f"{name}: {e}" if type(e) is RuntimeError else f"{name}: {type(e).__name__}: {e}")

    step("Журналы Claude", lambda: read_logs(con, cfg))
    step("Приложение Claude", lambda: read_app(con))
    live = live_sessions()
    known = dict(SOURCES)
    step("Свои источники (sources.py)", lambda: known.update(sources()))
    for a in cfg["agents"]:
        step(a["name"], lambda: known[a["source"]["type"]](con, a, live))
    if slow:
        step("Планировщик Windows", lambda: read_windows(con), slow_problems)
        step("Проекты и каталог", lambda: read_fleet(con, cfg), slow_problems)
        step("Копия базы", lambda: backup(cfg), slow_problems)
        for r in cfg.get("remote", []):
            step(r["name"], lambda: read_remote(con, r), slow_problems)
        con.execute("INSERT OR REPLACE INTO meta VALUES('slow_problems',?)", (json.dumps(slow_problems, ensure_ascii=False),))
    con.execute("INSERT OR REPLACE INTO meta VALUES('problems',?)", (json.dumps(problems, ensure_ascii=False),))
    con.execute("INSERT OR REPLACE INTO meta VALUES('collected',?)", (iso(utcnow()),))
    con.commit()
    con.close()
    return problems + slow_problems


if __name__ == "__main__":
    t = time.time()
    bad = collect()
    print(f"Готово за {time.time() - t:.0f} с.", *bad, sep="\n")
    sys.exit(bool(bad))

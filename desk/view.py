"""Готовит данные для страницы из data/desk.db и agents.json."""
import collections, datetime as dt, json, os, pathlib, re

import collect as C
import autostart, control, fleet, hub, launch

PRICES = json.loads((C.ROOT / "desk" / "prices.json").read_text(encoding="utf-8"))
STALE_DAYS = 14     # старый сбой ручного агента больше не считаем поломкой
ONLINE = hub.ONLINE
HERE = "Этот компьютер"
RUNS_SHOWN = 100
WIN_OK = {0, 267009, 267011}  # успешно, выполняется, ещё не запускалась


# коды планировщика Windows: что случилось и что с этим делать
WIN_CODES = {
    1: ("программа завершилась с ошибкой", "Причина обычно в журнале самой программы, в папке проекта"),
    267014: ("запуск прервали до конца: вышло отведённое время или задачу остановили", "Посмотрите, сколько времени задаче отведено в планировщике и чем был занят компьютер"),
    2147942402: ("Windows не нашла файл, который нужно запустить", "Проверьте путь в задаче: файл могли переместить или переименовать"),
    2147942667: ("указана несуществующая рабочая папка", "Проверьте папку в задаче: проект могли переместить"),
    2147943467: ("программа неожиданно завершилась", "Причина обычно в журнале самой программы, в папке проекта"),
    2147946720: ("Windows отказалась запускать задачу", "Проверьте условия задачи в планировщике: питание, сеть, вход пользователя"),
    2147750687: ("предыдущий запуск ещё шёл, новый не начался", "Если повторяется, запуск не укладывается в свой период"),
    3221225477: ("программа упала из-за ошибки доступа к памяти", "Причина обычно в библиотеке или драйвере: посмотрите журнал программы"),
    3221225786: ("программу закрыли во время работы: окно, выход из системы или выключение", "Если это были вы, ничего делать не нужно: следующий запуск пройдёт сам"),
    3221225794: ("программа не смогла запуститься, так бывает при выключении компьютера", "Дождитесь следующего запуска"),
}


def explain(code, last):
    """Сбой задачи Windows словами: (что случилось, что делать). Код остаётся в скобках для поиска."""
    what, todo = WIN_CODES.get(code, ("запуск закончился ошибкой", "Причина обычно в журнале самой программы, в папке проекта"))
    at = " " + C.parse(last).astimezone().strftime("%d.%m в %H:%M") if last else ""
    return f"Последний запуск{at}: {what} (код {code})", todo


def cost(m):
    """Стоимость одного ответа по ценам API; None, если цены модели нет."""
    model = re.sub(r"-\d{8}$", "", m["model"] or "")
    p = PRICES["models"].get(model)
    if not p:
        return None
    n = (m["input"], m["cw5"], m["cw1h"], m["cache_read"], m["output"])
    long = PRICES["long_prompt"].get(model)
    if long and sum(n[:4]) > long["over"]:
        p = long["prices"]
    usd = sum(a * b for a, b in zip(n, p)) / 1e6
    return usd * (PRICES["fast_multiplier"] if m["fast"] else 1) + m["searches"] * PRICES["web_search_each"]


def model_name(m):
    x = re.match(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?$", m or "")
    return f"{x[1].title()} {x[2]}{'.' + x[3] if x[3] else ''}" if x else m


def hint(note):
    """Что делать со сбоем."""
    t = (note or "").lower()
    if any(k in t for k in ("authenticate", "logged in", "claude auth login")):
        return "Войдите в Claude заново: выполните в терминале claude auth login"
    if "can't reach the api" in t or "enotfound" in t:
        return "Не было связи с сервером Claude. Проверьте интернет или DNS; следующий запуск попробует снова"
    if "limit" in t:
        return "Похоже, закончился лимит подписки. Дождитесь сброса"
    if "файла с результатом нет" in t:
        return "Откройте сессию агента и посмотрите, на чём он закончил"
    return None


class Projects:
    def __init__(self, cfg):
        self.fixed = [(p["folder"], p["name"]) for p in cfg["projects"]]
        self.roots, self.memo = cfg["project_roots"], {}

    def of(self, cwd):
        if cwd not in self.memo:
            self.memo[cwd] = self._find(cwd)
        return self.memo[cwd]

    def _find(self, cwd):
        for folder, name in self.fixed:
            if C.inside(cwd, folder):
                return name
        for root in self.roots:
            if cwd and C.inside(cwd, root) and C.norm(cwd) != C.norm(root):
                return pathlib.Path(os.path.relpath(cwd, root)).parts[0]
        return "Без проекта"


def sub_status(x, live, now, lost=False):
    if x["last_stop"] in ("end_turn", "stop_sequence"):
        return "ok"
    if lost:
        return "lost"
    fresh = x["last"] and now - C.parse(x["last"]) < dt.timedelta(minutes=30)
    return "running" if fresh and live.get(x["session"], (None,))[0] in ("busy", "waiting") else "error"


def ignored(cwd, cfg):
    """Временные папки: пробные запуски из них не теряются в расходе, но в список не внесённых не попадают."""
    return any(C.inside(cwd, os.path.expandvars(f)) for f in cfg.get("ignore_folders", []))


def alerts(cfg, limits, hour_usd, agents, now):
    """Тревоги по расходу. Пороги в разделе alerts файла agents.json, пустой порог выключает тревогу."""
    x, out = cfg.get("alerts", {}), []
    add = lambda key, name, note, hint=None, project="Подписка": out.append({"id": key, "status": "limit", "name": name, "project": project, "note": note, "hint": hint})
    # замер старше двух часов ничего не говорит о текущем окне
    if limits and now - C.parse(limits["at"]) < dt.timedelta(hours=2):
        for field, title, key in (("five_hour", "Пятичасовой лимит", "limit_five_hour"), ("week", "Недельный лимит", "limit_week")):
            if x.get(key) and (limits.get(field) or 0) >= x[key]:
                add(field, f"{title}: {limits[field]}%", f"Порог {x[key]}%", "Отложите необязательные запуски или поставьте расписания на паузу")
    if x.get("usd_per_hour") and hour_usd >= x["usd_per_hour"]:
        add("rate", "Необычно быстрый расход", f"За последний час около {hour_usd:.0f} $ по ценам API, порог {x['usd_per_hour']} $", "Проверьте, не зациклился ли агент: раздел «Процессы»")
    for a in agents:
        if a["weekly_limit_usd"] and a["week_usd"] > a["weekly_limit_usd"]:
            add("agent:" + a["id"], "Превышен недельный предел: " + a["name"], f"{a['week_usd']:.2f} $ из {a['weekly_limit_usd']} $ за 7 дней", project=a["project"])
    return out


def machines(con, now):
    """Другие машины и то, что они прислали последним."""
    return [{"name": x["name"], "seen": x["seen"], "skew": x["skew"], "online": (now - C.parse(x["seen"])).total_seconds() < ONLINE, "now": json.loads(x["snapshot"])}
            for x in con.execute("SELECT * FROM machines ORDER BY name")]


def processes():
    """Программы из папок проектов, которые работают сейчас."""
    projects = Projects(C.config())
    rows = [{**p, "project": projects.of(os.path.dirname(p["script"]))} for p in control.processes()]
    con = C.db()
    try:
        rows += [{**p, "machine": m["name"], "self": False} for m in machines(con, C.utcnow()) if m["online"] for p in m["now"]["programs"]]
    finally:
        con.close()
    return {"processes": sorted(rows, key=lambda p: (p["project"], p["started"] or ""))}


def task_status(t, now):
    """Задача планировщика на другой машине: (состояние, что случилось, что делать)."""
    if t["state"] == "Disabled":
        return "off", "На паузе", None
    if t["result"] not in WIN_OK and t["state"] != "Running":
        return ("error", *explain(t["result"], t["last"]))
    if t["state"] != "Running" and t["next"] and now - C.parse(t["next"]) > dt.timedelta(minutes=15):
        return "late", "Не запустилась вовремя", None
    return ("running" if t["state"] == "Running" else "ok"), None, None


def state():
    con, cfg, now = C.db(), C.config(), C.utcnow()
    meta = dict(con.execute("SELECT key,value FROM meta").fetchall())
    tasks, projects = json.loads(meta.get("app_tasks", "{}")), Projects(cfg)
    problems = json.loads(meta.get("problems", "[]")) + json.loads(meta.get("slow_problems", "[]"))
    week, month = C.iso(now - dt.timedelta(days=7)), C.iso(now - dt.timedelta(days=30))

    sessions = {s["id"]: s for s in con.execute("SELECT * FROM sessions")}
    runs = con.execute("SELECT * FROM runs ORDER BY started DESC").fetchall()
    agent_of = {r["session"]: r["agent"] for r in runs if r["session"]}
    others = machines(con, now)
    claimed = {x["id"]: x for x in con.execute("SELECT * FROM session_machine")}  # сессии с других машин

    def where(sid):
        """Проект сессии: для чужой машины его назвала она сама, пути у неё свои."""
        if sid in claimed:
            return claimed[sid]["project"]
        s = sessions.get(sid)
        return projects.of(s["cwd"] if s else None)

    machine_week = collections.Counter()

    # ---- расход: по сессиям для запусков, по проектам за неделю
    use = collections.defaultdict(lambda: dict(input=0, cache=0, output=0, usd=0.0, models=collections.Counter()))
    spend = collections.defaultdict(lambda: dict(agents=0.0, other=0.0, output=0, models=collections.Counter()))
    agent_week, unknown = collections.Counter(), set()
    hour_usd, hour_ago = 0.0, C.iso(now - dt.timedelta(hours=1))
    today = now.astimezone().date()
    daily = dict.fromkeys((str(today - dt.timedelta(days=i)) for i in range(13, -1, -1)), 0.0)  # расход по дням, местное время
    for m in con.execute("SELECT * FROM messages WHERE is_copy<2"):
        usd = cost(m)
        if usd is None:
            if (m["model"] or "").startswith("claude-"):
                unknown.add(m["model"])
            usd = 0.0
        if (m["ts"] or "") >= hour_ago:
            hour_usd += usd
        if m["ts"]:
            day = str(C.parse(m["ts"]).astimezone().date())
            if day in daily:
                daily[day] += usd
        who = agent_of.get(m["session"])
        if who:
            u = use[m["session"]]
            u["input"] += m["input"]
            u["cache"] += m["cw5"] + m["cw1h"] + m["cache_read"]
            u["output"] += m["output"]
            u["usd"] += usd
            u["models"][model_name(m["model"])] += m["output"]
        if (m["ts"] or "") >= week:
            p = spend[where(m["session"])]
            machine_week[claimed[m["session"]]["machine"] if m["session"] in claimed else HERE] += usd
            p["agents" if who else "other"] += usd
            p["output"] += m["output"]
            p["models"][model_name(m["model"])] += usd
            if who:
                agent_week[who] += usd
    # служебные запросы (например, поиск в интернете) в журнал не попадают, но входят в итог самого Claude;
    # у продолженной сессии итог бывает только за последнюю часть, поэтому берём большее из двух
    for sid, who in agent_of.items():
        s = sessions.get(sid)
        extra = (s["reported_usd"] or 0) - use[sid]["usd"] if s else 0
        if extra > 0:
            use[sid]["usd"] += extra
            if (s["last"] or "") >= week:
                agent_week[who] += extra
                spend[where(sid)]["agents"] += extra
    if unknown:
        problems.append("Нет цены для моделей: " + ", ".join(sorted(unknown)) + ". Добавьте их в desk/prices.json")

    # ---- агенты
    local = {x["cli_id"]: x["local_id"] for x in con.execute("SELECT * FROM app_sessions")}
    agents, by_agent = [], collections.defaultdict(list)
    for r in runs:
        u = use.get(r["session"]) if r["session"] else None
        t0, t1 = C.parse(r["started"]), C.parse(r["finished"])
        by_agent[r["agent"]].append({
            "started": r["started"], "seconds": round((t1 - t0).total_seconds()) if t1 else None,
            "status": r["status"], "note": r["note"], "hint": hint(r["note"]) if r["status"] == "error" else None,
            "models": [k for k, _ in u["models"].most_common()] if u else [],
            "tokens": {k: u[k] for k in ("input", "cache", "output")} if u else None,
            "usd": round(u["usd"], 4) if u else None, "result": r["result_file"],
            "open": "claude://claude.ai/epitaxy/" + local[r["session"]] if r["session"] in local else None})
    for a in cfg["agents"]:
        rs, src = by_agent.get(a["id"], []), a["source"]
        last, task = rs[0] if rs else None, tasks.get(src.get("task_id"))
        status, note, tip, nxt, sched = last["status"] if last else "never", last and last["note"], last and last["hint"], None, a.get("schedule_text")
        here = now.astimezone()
        if src["type"] == "app_task":
            if not task:
                status, note = "off", "Задача не найдена в приложении Claude"
            elif not task["enabled"]:
                status, note = "off", "Расписание выключено"
            elif task["cronExpression"]:
                sched = task["cronExpression"]
                nxt = C.iso(C.cron_near(sched, here, False))
                due = C.cron_near(sched, here, True)
                floor = max(task["createdAt"] or 0, task["changedByClaudeAt"] or 0) / 1000
                late = now - due > dt.timedelta(minutes=C.RUN_GRACE_MIN)
                if status not in ("running", "waiting") and due.timestamp() > floor and late and (not last or C.parse(last["started"]) < due):
                    status, note, tip = "late", "Не запустился вовремя, ждали " + due.strftime("%d.%m в %H:%M"), "Откройте приложение Claude: пропущенный запуск начнётся сам"
        elif a.get("max_gap_hours") and last and status == "ok" and now - C.parse(last["started"]) > dt.timedelta(hours=a["max_gap_hours"]):
            status, note, tip = "late", f"Нет запусков дольше {a['max_gap_hours']} часов", "Возможно, нечего разбирать. Если нет, проверьте задачу в планировщике Windows"
        recent = [r for r in rs if r["started"] >= month]
        broken = status == "late" or (status == "error" and now - C.parse(last["started"]) < dt.timedelta(days=STALE_DAYS))
        agents.append({
            **{k: a.get(k) for k in ("id", "name", "project", "role", "does", "weekly_limit_usd", "task")},
            "app_task": src.get("task_id") if task else None, "paused": bool(task and not task["enabled"]),
            "status": status, "note": note, "hint": tip, "broken": broken, "schedule": sched, "next": nxt,
            "ok30": sum(r["status"] == "ok" for r in recent), "all30": sum(r["status"] in ("ok", "error") for r in recent),
            "week_usd": round(agent_week[a["id"]], 4), "total_runs": len(rs), "runs": rs[:RUNS_SHOWN]})

    # ---- автоматизация без LLM
    win = {t["name"]: t for t in con.execute("SELECT * FROM win_tasks")}
    autos = []
    for x in cfg["automations"]:
        t = win.get(x["task"])
        todo = None
        if not t:
            st, note = "off", "Задачи нет в планировщике Windows"
        elif t["state"] == "Disabled":
            st, note = "off", "На паузе"
        elif x.get("always") and t["state"] != "Running":
            st, note = "error", "Должна работать постоянно, но остановлена"
        elif t["result"] not in WIN_OK and t["state"] != "Running":
            st = "error"
            note, todo = explain(t["result"], t["last"])
        elif t["state"] != "Running" and t["next"] and now - C.parse(t["next"]) > dt.timedelta(minutes=15):
            st, note = "late", "Не запустилась вовремя"
        else:
            st, note = ("running", None) if t["state"] == "Running" else ("ok", None)
        autos.append({"name": x["task"], "project": x["project"], "does": x["does"], "status": st, "note": note, "hint": todo, "task": x["task"] if t else None,
                      "paused": bool(t and t["state"] == "Disabled"), "working": bool(t and t["state"] == "Running"), "always": bool(x.get("always")),
                      "last": t and t["last"], "next": t and t["next"], "broken": st in ("error", "late")})

    # ---- задания на чужих серверах
    fails = dict(con.execute("SELECT source||'/'||job, MAX(at) FROM remote_fails GROUP BY source, job").fetchall())
    for r in cfg.get("remote", []):
        rows = con.execute("SELECT * FROM remote_jobs WHERE source=? ORDER BY rowid", (r["id"],)).fetchall()
        for x in rows:
            autos.append({"name": x["label"][:1].upper() + x["label"][1:], "project": r["project"], "does": r["name"], "status": x["status"],
                          "note": x["note"], "last": x["last"], "next": None, "broken": x["status"] in ("error", "late"),
                          "remote": True, "failed": fails.get(f"{r['id']}/{x['job']}")})
        if not rows:
            autos.append({"name": r["name"], "project": r["project"], "does": "Задания на сервере", "status": "off", "note": "Ещё не подключён к пульту",
                          "last": None, "next": None, "broken": False, "remote": True, "failed": None})

    # ---- то, что запускается само, но в список не внесено
    unlisted, listed = [], {x["task"] for x in cfg["automations"]} | {name for name, *_ in autostart.TASKS.values()}
    roots = [r.lower() for r in cfg["project_roots"]] + [p["folder"].lower() for p in cfg["projects"]]
    for t in win.values():
        if t["name"] not in listed and any(r in (t["action"] or "").lower() for r in roots):
            unlisted.append({"name": t["name"], "what": "задача в планировщике Windows"})
    known = {a["source"].get("task_id") for a in cfg["agents"]}
    unlisted += [{"name": t["displayName"] or k, "what": "задача в приложении Claude"} for k, t in tasks.items() if k not in known]
    strangers = collections.Counter()
    for s in sessions.values():
        if s["id"] in claimed or ignored(s["cwd"], cfg) or s["is_copy"] or s["entrypoint"] in (None, "claude-desktop") or (s["last"] or "") < week or s["id"] in agent_of:
            continue
        if any(C.inside(s["cwd"], n["folder"]) and (s["prompt_head"] or "").startswith(n.get("prompt_starts", "")) for n in cfg["not_agents"]):
            continue
        project = projects.of(s["cwd"])
        strangers[s["cwd"] if project == "Без проекта" else project] += 1
    unlisted += [{"name": k, "what": f"запуски Claude без окна за неделю: {n}"} for k, n in strangers.items()]

    # ---- сессии и субагенты
    live = C.live_sessions()
    for m in others:
        if m["online"]:
            live.update({o["session"]: (o["status"], o["waiting"]) for o in m["now"]["open"] if claimed.get(o["session"]) and claimed[o["session"]]["machine"] == m["name"]})
    lost = {m["name"] for m in others if not m["online"]}
    subs = []
    for x in con.execute("SELECT * FROM subagents WHERE last>=? ORDER BY started DESC", (C.iso(now - dt.timedelta(days=2)),)):
        machine = claimed[x["session"]]["machine"] if x["session"] in claimed else None
        subs.append({"session": x["session"], "type": x["type"], "task": x["task"], "model": model_name(x["model"]), "started": x["started"], "status": sub_status(x, live, now, machine in lost),
                     "seconds": round((C.parse(x["last"]) - C.parse(x["started"])).total_seconds()), "project": where(x["session"]), "machine": machine})
    opened = []
    for x in control.sessions():
        s = sessions.get(x["session"])
        done, detail = launch.job_state(x["job"]) if x["job"] else (None, None)
        opened.append({"key": x["key"], "session": x["session"], "name": x["name"] or "Без названия", "role": x["role"], "project": projects.of(x["cwd"]),
                       "status": {"busy": "running", "waiting": "waiting"}.get(x["status"], "idle"), "started": C.iso(dt.datetime.fromtimestamp(x["started"] / 1000, dt.timezone.utc)) if x["started"] else None,
                       "last": s["last"] if s else None, "app": x["from"] == "claude-desktop", "agent": x["session"] in agent_of,
                       "open": "claude://claude.ai/epitaxy/" + x["host"] if x["host"] else None,
                       "opener": (control.launcher(x) or {}).get("name"), "job": done or ("working" if x["job"] else None), "talk": bool(x["job"]), "detail": detail if done in ("done", "failed", "blocked") else None})
    here = {x["session"] for x in opened}
    for m in others:
        for o in m["now"]["open"] if m["online"] else []:
            if o["session"] not in here:  # остановить чужую сессию можно, если машина это разрешила
                s = sessions.get(o["session"])
                opened.append({"key": None, "session": o["session"], "name": o["name"] or "Без названия", "role": o["role"], "project": o["project"], "machine": m["name"],
                               "status": {"busy": "running", "waiting": "waiting"}.get(o["status"], "idle"), "started": o["started"],
                               "last": s["last"] if s else None, "app": False, "agent": False, "open": None, "job": o.get("job"), "stop": bool((m["now"].get("control") or {}).get("stop")),
                               "talk": bool(o.get("job") and (m["now"].get("control") or {}).get("talk"))})
        for t in m["now"]["tasks"]:
            st, note, todo = task_status(t, now) if m["online"] else ("lost", "Машина не на связи", None)
            autos.append({"name": t["name"], "project": t["project"], "does": "Задача планировщика Windows", "machine": m["name"], "status": st, "note": note, "hint": todo,
                          "last": t["last"], "next": t["next"] if m["online"] and t["state"] != "Disabled" else None, "broken": st in ("error", "late")})
    # закончившие агенты: процесса уже нет, но разговор можно прочитать и продолжить
    shown = {x["session"] for x in opened}
    finished = [{**{k: j[k] for k in ("session", "name", "state", "at")}, "project": projects.of(j["cwd"]), "machine": None} for j in launch.jobs().values()]
    finished += [{**j, "machine": m["name"]} for m in others if m["online"] for j in m["now"].get("jobs") or []]
    finished = sorted((j for j in finished if j["session"] not in shown), key=lambda j: j["at"], reverse=True)[:30]
    opened.sort(key=lambda x: (["waiting", "running", "idle"].index(x["status"]), x["project"]))

    # ---- каталог: где используется на самом деле, видно по журналам
    base, cat = json.loads(meta.get("fleet", "{}")), fleet.catalog()
    skills = {s["name"]: {**s, "uses": 0, "used": collections.Counter(), "last": None} for s in base.get("skills", [])}
    known = {n: (g, text) for g, x in cat["skills"].items() for n, text in x.items()}
    for x in con.execute("SELECT * FROM skill_uses"):
        n = x["name"].rsplit(":", 1)[-1]
        k = skills.setdefault(n, {"name": n, "group": known.get(n, ("Без описания",))[0], "does": known.get(n, ("", "Встроенный или уже удалённый скилл"))[1], "everywhere": n in known, "projects": [], "uses": 0, "used": collections.Counter(), "last": None})
        k["uses"] += 1
        k["used"][where(x["session"])] += 1
        k["last"] = max(k["last"] or "", x["ts"] or "")
    for k in skills.values():
        k["used"] = [n for n, _ in k["used"].most_common() if n != "Без проекта"]
    launches = dict(con.execute("SELECT type, COUNT(*) FROM subagents GROUP BY type").fetchall())
    cloud = collections.defaultdict(lambda: dict(usd=0.0, projects=collections.Counter()))
    for m in con.execute("SELECT * FROM messages WHERE is_copy<2 AND ts>=?", (month,)):
        if (m["model"] or "").startswith("claude-"):
            usd = cost(m) or 0
            c = cloud[model_name(m["model"])]
            c["usd"] += usd
            c["projects"][where(m["session"])] += usd
    claude = sorted(({"name": k, "does": cat["claude_models"].get(k.split()[0], ""), "usd": round(v["usd"], 2), "projects": [n for n, _ in v["projects"].most_common() if n != "Без проекта"]} for k, v in cloud.items()), key=lambda x: -x["usd"])
    book = {"skills": list(skills.values()), "skill_groups": cat["skill_groups"], "roles": [{**r, "launches": launches.get(r["name"], 0)} for r in base.get("roles", [])],
            "models": base.get("models", []), "model_kinds": cat["model_kinds"], "claude": claude, "disks": base.get("disks", {}), "stack": base.get("stack", []), "stack_groups": cat["stack_groups"]}
    log = [dict(x) for x in con.execute("SELECT * FROM actions ORDER BY at DESC LIMIT 20")]

    # ---- проекты: все папки и всё, где что-то работает или был расход
    about = {p["name"]: p for p in base.get("projects", [])}
    names = set(about) | {x["project"] for x in opened if x.get("machine")} | {a["project"] for a in agents} | {x["project"] for x in autos} | {k for k, v in spend.items() if v["agents"] + v["other"] > 0}
    out = []
    for n in names:
        v = spend[n]
        p, recent = about.get(n, {}), max((s["last"] or "" for s in sessions.values() if where(s["id"]) == n), default="") or None
        problems += [f"{n}: {x}" for x in p.get("problems", [])]
        out.append({"name": n, **{k: p.get(k) for k in ("does", "folder", "tasks", "git", "stack", "pult")}, "active_at": recent,
                    "sessions": sum(x["project"] == n and x["status"] == "running" for x in opened),
                    "waiting_sessions": sum(x["project"] == n and x["status"] == "waiting" for x in opened),
                    "agents": sum(a["project"] == n for a in agents), "automations": sum(x["project"] == n for x in autos),
                    "waiting": sum(a["project"] == n and a["status"] == "waiting" for a in agents),
                    "broken": sum(x["project"] == n and x["broken"] for x in agents + autos),
                    "usd_agents": round(v["agents"], 4), "usd_other": round(v["other"], 4), "output": v["output"],
                    "models": [[k, round(c, 4)] for k, c in v["models"].most_common()]})
    out.sort(key=lambda p: p["active_at"] or (p["git"] or {}).get("at") or "", reverse=True)
    con.close()
    # лимит общий на аккаунт: берём самый свежий замер с любой машины
    live = json.loads(meta.get("live_limits") or "null")
    limits = max((x for x in [live, C.plan_limits(), *(m["now"]["limits"] for m in others)] if x), key=lambda x: x["at"], default=None)
    park = []
    if others:
        park.append({"name": HERE, "online": True, "seen": meta.get("collected"), "skew": 0, "version": None,
                     "sessions": sum(not x.get("machine") for x in opened), "usd_week": round(machine_week[HERE], 4)})
    for m in others:
        park.append({"name": m["name"], "online": m["online"], "seen": m["seen"], "skew": m["skew"], "version": m["now"]["version"],
                     "sessions": len(m["now"]["open"]), "usd_week": round(machine_week[m["name"]], 4)})
    # где можно запустить агента
    places = [{"machine": None, "name": HERE, "projects": sorted(launch.folders(), key=str.lower), "modes": launch.MODES, "talk": True, "problem": None if launch.claude_exe() else launch.INSTALL}]
    for m in others:
        c = m["now"].get("control")
        why = "нет связи" if not m["online"] else "только просмотр" if not c or not c["start"] else c["problem"]
        places.append({"machine": m["name"], "name": m["name"], "projects": sorted(c["projects"], key=str.lower) if c else [], "modes": c["modes"] if c else [], "talk": bool(c and c.get("talk")), "problem": why})
    return {"alerts": alerts(cfg, limits, hour_usd, agents, now), "machines": park, "places": places, "collected": meta.get("collected"), "problems": problems, "limits": limits, "limit_marks": cfg.get("alerts", {}), "prices_checked": PRICES["checked"],
            "projects": out, "agents": agents, "automations": autos, "unlisted": unlisted,
            "sessions": opened, "recent": finished, "subagents": subs, "daily": [[d, round(v, 2)] for d, v in daily.items()], "book": book, "log": log, "ready": bool(base)}

"""Связь с другими машинами. Отдельный порт с двумя действиями: POST /ingest принимает данные, POST /work отдаёт команды.

Настройка в data/hub.json: адрес `listen`, порт и отпечатки ключей машин (их пишет desk/newkey.py).
Пока адрес не вписан, порт не открывается. Имя машины берётся по ключу, а не из присланного.
Присланному не доверяем: берём только известные поля, проверяем тип и обрезаем длину.
Машина не может изменить сессию этого компьютера или другой машины.

Команды: главный ПК никуда не подключается. Машина сама спрашивает, нет ли для неё работы, и отвечает, что вышло.
Очередь в памяти, команда выдаётся один раз. Не забрали вовремя: команда отменяется, позже она уже не выполнится.
"""
import hashlib, http.server, json, re, secrets, threading, time, traceback

import collect as C
import launch

PORT = 8791
MAX_BODY = 4 * 2**20
PICKUP, REPLY = 20, 120  # секунд: забрать команду и ответить на неё
ONLINE = 120             # секунд: дольше без посылки, и машина считается отключённой
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,9})?Z")


def settings():
    """Читается при каждом запросе: удалённый из файла ключ перестаёт действовать сразу."""
    try:
        return json.loads((C.DB.parent / "hub.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def who(key):
    mark = hashlib.sha256(key.encode()).hexdigest()
    return next((name for name, x in settings().get("machines", {}).items() if secrets.compare_digest(x, mark)), None)


# ------------------------------------------------------------------ проверка присланного

def text(x, n=200):
    return x[:n] if isinstance(x, str) else None


def whole(x):
    return min(max(int(x), 0), 10**12) if isinstance(x, (int, float)) and x == x else 0


def when(x):
    if not (isinstance(x, str) and TIME.fullmatch(x)):
        return None
    try:
        C.parse(x)
    except ValueError:
        return None
    return x


def records(x, limit=2000):
    return [r for r in x[:limit] if isinstance(r, dict)] if isinstance(x, list) else []


def snapshot(s):
    """Что происходит на машине прямо сейчас."""
    s = s if isinstance(s, dict) else {}
    limits = s.get("limits") if isinstance(s.get("limits"), dict) else {}
    number = lambda v: v if isinstance(v, (int, float)) else None
    ctl = s.get("control") if isinstance(s.get("control"), dict) else None
    return {
        "open": [{"session": text(o.get("session"), 80), "name": text(o.get("name"), 120), "role": text(o.get("role"), 80), "project": text(o.get("project"), 120) or "Без проекта",
                  "status": text(o.get("status"), 20), "job": text(o.get("job"), 20), "waiting": text(o.get("waiting"), 80), "started": when(o.get("started"))} for o in records(s.get("open"), 200) if text(o.get("session"), 80)],
        "programs": [{"project": text(p.get("project"), 120) or "Без проекта", "script": text(p.get("script"), 300) or "?", "started": when(p.get("started")), "mb": whole(p.get("mb")),
                      "ports": [whole(x) for x in (p.get("ports") if isinstance(p.get("ports"), list) else [])[:20]]} for p in records(s.get("programs"), 300)],
        "tasks": [{"name": text(t.get("name"), 200) or "?", "project": text(t.get("project"), 120) or "Без проекта", "state": text(t.get("state"), 20), "result": whole(t.get("result")),
                   "last": when(t.get("last")), "next": when(t.get("next"))} for t in records(s.get("tasks"), 300)],
        "limits": {"at": when(limits.get("at")), "five_hour": number(limits.get("five_hour")), "week": number(limits.get("week"))} if when(limits.get("at")) else None,
        "version": text(s.get("version"), 40),
        "jobs": [{"session": text(j.get("session"), 80), "name": text(j.get("name"), 120), "project": text(j.get("project"), 120) or "Без проекта", "state": text(j.get("state"), 20), "at": when(j.get("at"))}
                 for j in records(s.get("jobs"), 200) if text(j.get("session"), 80) and when(j.get("at"))],
        # что машина разрешила делать с собой; без этого поля её можно только смотреть
        "control": ctl and {"start": ctl.get("start") is True, "stop": ctl.get("stop") is True, "problem": text(ctl.get("problem"), 200),
                            "talk": ctl.get("talk") is True, "modes": [m for m in launch.MODES if isinstance(ctl.get("modes"), list) and m in ctl["modes"]],
                            "projects": [p[:120] for p in (ctl.get("projects") if isinstance(ctl.get("projects"), list) else [])[:300] if isinstance(p, str)]},
    }


# ------------------------------------------------------------------ запись

def apply(con, machine, data):
    """Складывает одну посылку в базу одной транзакцией."""
    mine = {}

    def owns(sid):
        """Сессия принадлежит этой машине; незнакомую закрепляем за ней."""
        if not sid:
            return False
        if sid not in mine:
            row = con.execute("SELECT machine FROM session_machine WHERE id=?", (sid,)).fetchone()
            if not row and not con.execute("SELECT 1 FROM sessions WHERE id=?", (sid,)).fetchone():
                con.execute("INSERT INTO session_machine VALUES(?,?,?)", (sid, machine, "Без проекта"))
                row = {"machine": machine}
            mine[sid] = bool(row) and row["machine"] == machine
        return mine[sid]

    rows = data.get("rows") if isinstance(data.get("rows"), dict) else {}
    with con:
        for s in records(rows.get("sessions")):
            sid = text(s.get("id"), 80)
            if not owns(sid):
                continue
            con.execute("UPDATE session_machine SET project=? WHERE id=?", (text(s.get("project"), 120) or "Без проекта", sid))
            usd = s.get("reported_usd")
            con.execute("""INSERT INTO sessions(id,entrypoint,started,last,last_stop,error,reported_usd,is_copy) VALUES(?,?,?,?,?,?,?,?)
              ON CONFLICT(id) DO UPDATE SET entrypoint=excluded.entrypoint, started=excluded.started, last=excluded.last,
                last_stop=excluded.last_stop, error=excluded.error, reported_usd=excluded.reported_usd, is_copy=excluded.is_copy""",
                        (sid, text(s.get("entrypoint"), 40), when(s.get("started")), when(s.get("last")), text(s.get("last_stop"), 40),
                         text(s.get("error"), 300), usd if isinstance(usd, (int, float)) else None, min(whole(s.get("is_copy")), 2)))
        for m in records(rows.get("messages")):
            mid, sid = text(m.get("id"), 120), text(m.get("session"), 80)
            if mid and owns(sid):
                con.execute("""INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                  input=MAX(input,excluded.input), cw5=MAX(cw5,excluded.cw5), cw1h=MAX(cw1h,excluded.cw1h), cache_read=MAX(cache_read,excluded.cache_read),
                  output=MAX(output,excluded.output), searches=MAX(searches,excluded.searches), is_copy=excluded.is_copy
                  WHERE messages.session=excluded.session""",
                            (mid, sid, when(m.get("ts")), text(m.get("model"), 80) or "",
                             *(whole(m.get(k)) for k in ("input", "cw5", "cw1h", "cache_read", "output", "searches")), int(bool(m.get("fast"))), min(whole(m.get("is_copy")), 2)))
        for a in records(rows.get("subagents")):
            aid, sid, started, last = text(a.get("id"), 80), text(a.get("session"), 80), when(a.get("started")), when(a.get("last"))
            if aid and started and last and owns(sid):
                con.execute("""INSERT INTO subagents VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                  type=excluded.type, task=excluded.task, model=excluded.model, last=excluded.last, last_stop=excluded.last_stop
                  WHERE subagents.session=excluded.session""",
                            (aid, sid, text(a.get("type"), 80), text(a.get("task"), 120), text(a.get("model"), 80), started, last, text(a.get("last_stop"), 40)))
        for k in records(rows.get("skill_uses")):
            kid, sid = text(k.get("id"), 120), text(k.get("session"), 80)
            if kid and text(k.get("name"), 120) and owns(sid):
                con.execute("INSERT OR IGNORE INTO skill_uses VALUES(?,?,?,?)", (kid, sid, when(k.get("ts")) or "", text(k.get("name"), 120)))
        sent, now = when(data.get("sent")), C.utcnow()
        skew = int((C.parse(sent) - now).total_seconds()) if sent else 0
        con.execute("INSERT OR REPLACE INTO machines VALUES(?,?,?,?)", (machine, C.iso(now), skew, json.dumps(snapshot(data.get("snapshot")), ensure_ascii=False)))


# ------------------------------------------------------------------ команды

class Order:
    def __init__(self, machine, command):
        self.id, self.machine, self.command = secrets.token_urlsafe(12), machine, command
        self.taken, self.done, self.error, self.result = threading.Event(), threading.Event(), None, None


RIGHT = {"start": "start", "end": "stop", "reply": "talk", "decide": "talk", "read": "talk"}  # какое разрешение машины нужно команде
orders, orders_lock = {}, threading.Lock()  # выданные и ждущие команды: {номер: Order}


def order(machine, command):
    """Отдаёт команду машине и ждёт ответа. Возвращает (текст ошибки или None, присланное в ответ)."""
    con = C.db()
    try:
        row = con.execute("SELECT seen, snapshot FROM machines WHERE name=?", (machine,)).fetchone()
    finally:
        con.close()
    if not row or machine not in settings().get("machines", {}):
        return "Такой машины пульт не знает", None
    if (C.utcnow() - C.parse(row["seen"])).total_seconds() > ONLINE:
        return f"{machine} не на связи", None
    if not (json.loads(row["snapshot"]).get("control") or {}).get(RIGHT[command["action"]]):
        return f"На {machine} это не разрешено. Разрешение даёт update.cmd на той машине", None
    x = Order(machine, command)
    with orders_lock:
        orders[x.id] = x
    try:
        x.taken.wait(PICKUP)
        with orders_lock:
            if not x.taken.is_set():
                del orders[x.id]
                return f"{machine} не забрал команду, она отменена. Проверьте, что ноутбук не спит", None
        if not x.done.wait(REPLY):
            return f"{machine} забрал команду, но не ответил. Посмотрите в списке сессий, выполнена ли она", None
        return x.error, x.result
    finally:
        with orders_lock:
            orders.pop(x.id, None)


def talk(x):
    """Разговор с агентом, присланный другой машиной: только известные поля, на диск не попадает."""
    return {"state": text(x.get("state"), 20), "status": text(x.get("status"), 20),
            "items": [{"who": i["who"], "text": text(i.get("text"), 7000) or ""} for i in records(x.get("items"), launch.SHOWN) if i.get("who") in ("you", "agent", "step")],
            "asks": [{"id": text(a.get("id"), 40), "tool": text(a.get("tool"), 80), "title": text(a.get("title"), 300), "text": text(a.get("text"), launch.ASK_MAX + 100) or "", "at": when(a.get("at")),
                      "whole": a.get("whole") is True, "edits": a.get("edits") is True,
                      "questions": [{"question": text(q.get("question"), 2000) or "", "many": q.get("many") is True,
                                     "options": [{"label": text(o.get("label"), 300) or "", "about": text(o.get("about"), 600) or ""} for o in records(q.get("options"), 20)]} for q in records(a.get("questions"), 10)]}
                     for a in records(x.get("asks"), 20)]}


def work(machine, data):
    """Машина сообщает, что сделала, и забирает новое. Чужих команд она не видит и ответить на них не может."""
    with orders_lock:
        for d in records(data.get("done"), 50):
            x = orders.get(text(d.get("id"), 40))
            if x and x.machine == machine and x.taken.is_set():
                x.error, x.result = text(d.get("error"), 400), talk(d["result"]) if isinstance(d.get("result"), dict) else None
                x.done.set()
        new = [x for x in orders.values() if x.machine == machine and not x.taken.is_set()]
        for x in new:
            x.taken.set()
    return {"orders": [{"id": x.id, **x.command} for x in new]}


# ------------------------------------------------------------------ порт

class Handler(http.server.BaseHTTPRequestHandler):
    timeout = 30  # медленный отправитель не держит поток вечно

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = 0
        key = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        machine = who(key) if key else None
        if not machine or self.path not in ("/ingest", "/work") or not 0 < size <= MAX_BODY:
            self.close_connection = True
            if 0 < size <= MAX_BODY:
                self.rfile.read(size)  # иначе Windows обрывает соединение раньше, чем дойдёт отказ
            return self.answer(401 if not machine else 400)
        try:
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self.answer(400)
        if self.path == "/work":
            return self.answer(200, json.dumps(work(machine, data), ensure_ascii=False).encode())
        try:
            con = C.db()
            try:
                apply(con, machine, data)
            finally:
                con.close()
        except Exception:
            traceback.print_exc()
            return self.answer(500)
        self.answer(200)

    def answer(self, code, body=b""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class Server(http.server.ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


def start():
    """Открывает порт, когда адрес вписан. Tailscale может подняться позже пульта, поэтому пробуем снова."""
    def run():
        while True:
            x = settings()
            address = x.get("listen")
            if address in ("0.0.0.0", "::"):
                print("hub.json: адрес «все сети» не принимается, впишите адрес Tailscale", flush=True)
            elif address:
                try:
                    srv = Server((address, int(x.get("port", PORT))), Handler)
                except OSError as e:
                    print("Приём с машин пока не открыт:", e, flush=True)
                else:
                    print(f"Приём с машин: {address}:{srv.server_port}", flush=True)
                    return srv.serve_forever()
            time.sleep(60)
    threading.Thread(target=run, daemon=True).start()

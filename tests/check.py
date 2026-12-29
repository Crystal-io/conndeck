"""Проверка ConnDeck:  python -X utf8 tests/check.py

Личная папка, правила (расписание, статусы, цены, подсказки), чтение журналов и чужие серверы.
Всё на временных данных.
"""
import datetime as dt, http.server, json, pathlib, sys, tempfile, threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desk"))
import collect as C, fleet, view

failed = 0
def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(("  да   " if ok else "  НЕТ  ") + name + (f"  ({detail})" if detail else ""))


print("Личная папка")
with tempfile.TemporaryDirectory() as d:
    keep, C.SETTINGS = C.SETTINGS, pathlib.Path(d) / "my"
    check("без настроек пульт работает", C.config()["agents"] == [] and C.sources() == C.SOURCES and fleet.catalog()["models"] == [])
    C.SETTINGS.mkdir()
    (C.SETTINGS / "agents.json").write_text('{"project_roots": ["D:/x"]}', encoding="utf-8")
    (C.SETTINGS / "catalog.json").write_text('{"projects": {"p": {"does": "д"}}, "skills": {"Дизайн": {"мой": "м"}}}', encoding="utf-8")
    (C.SETTINGS / "sources.py").write_text("SOURCES = {'own': print}", encoding="utf-8")
    cat = fleet.catalog()
    check("настройки читаются", C.config()["project_roots"] == ["D:/x"] and C.config()["agents"] == [])
    check("личный каталог дополняет общий", cat["projects"]["p"]["does"] == "д" and cat["skills"]["Дизайн"]["мой"] == "м" and len(cat["skills"]["Дизайн"]) > 1)
    check("свой источник добавлен к встроенным", set(C.sources()) == {"app_task", "logs", "own"})
    C.SETTINGS = ROOT / "examples"
    check("примеры читаются", len(C.config()["agents"]) == 2 and "my-app" in fleet.catalog()["projects"])
    C.SETTINGS = keep

print("Правила")
t = lambda s: dt.datetime.strptime(s, "%Y-%m-%d %H:%M").astimezone()
f = lambda e, now, back: C.cron_near(e, t(now), back).strftime("%Y-%m-%d %H:%M")
check("понедельник 6:00, следующий", f("0 6 * * 1", "2026-12-25 08:00", False) == "2026-12-28 06:00")
check("понедельник 6:00, прошлый", f("0 6 * * 1", "2026-12-28 06:00", True) == "2026-12-28 06:00")
check("каждые 15 минут", f("*/15 * * * *", "2026-12-25 08:01", False) == "2026-12-25 08:15")
check("воскресенье как 7", f("30 9 * * 7", "2026-12-25 08:00", False) == "2026-12-27 09:30")
old, s = "2026-12-01T10:00:00Z", lambda **k: {"id": "x", "last_stop": "end_turn", "error": None, "last": "2026-12-01T10:00:00Z", **k}
check("ждёт разрешения", C.session_status(s(), {"x": ("waiting", "permission prompt")})[0] == "waiting")
check("идёт", C.session_status(s(last_stop="tool_use"), {"x": ("busy", None)})[0] == "running")
check("закончил", C.session_status(s(), {})[0] == "ok")
check("оборвался", C.session_status(s(last_stop="user"), {})[0] == "error")
check("ошибка", C.session_status(s(last_stop="error", error="x"), {}) == ("error", "x"))
m = dict(model="claude-opus-5-6", input=50000, cw5=0, cw1h=0, cache_read=0, output=15000, searches=0, fast=0)
check("цена как в примере из документации", abs(view.cost(m) - 0.50) < 1e-9)
check("Haiku дороже после 100 тысяч", abs(view.cost({**m, "model": "claude-haiku-5-5", "input": 200000, "output": 0}) - 0.10) < 1e-9)
check("неизвестная модель без цены", view.cost({**m, "model": "claude-new-9"}) is None)
check("подсказка про вход", "auth login" in view.hint("Failed to authenticate: this login reached its time limit"))
check("подсказка про связь", "связи" in view.hint("API Error: Can't reach the API server"))

print("Журнал читается по частям без потерь и повторов")
with tempfile.TemporaryDirectory() as d:
    keep = C.DB, C.LOGS
    C.DB, C.LOGS = pathlib.Path(d) / "t.db", pathlib.Path(d) / "logs"
    p = C.LOGS / "proj" / "s1.jsonl"
    p.parent.mkdir(parents=True)
    row = lambda i, out, stop: json.dumps({"type": "assistant", "timestamp": f"2026-12-01T10:00:0{i}Z", "cwd": "D:\\x", "entrypoint": "sdk-cli", "message": {"id": f"m{i}", "model": "claude-opus-5-6", "stop_reason": stop, "content": [], "usage": {"input_tokens": 1, "output_tokens": out}}}, separators=(",", ":")) + "\n"
    c2 = C.db()
    p.write_text(row(1, 5, "tool_use") + row(1, 7, "tool_use") + row(2, 9, "end_turn")[:40], encoding="utf-8")
    C.read_log(c2, str(p), 0)
    one = c2.execute("SELECT COUNT(*),SUM(output) FROM messages").fetchone()
    p.write_text(row(1, 5, "tool_use") + row(1, 7, "tool_use") + row(2, 9, "end_turn"), encoding="utf-8")
    C.read_log(c2, str(p), 0)
    two = c2.execute("SELECT COUNT(*),SUM(output) FROM messages").fetchone()
    check("недописанная строка ждёт", tuple(one) == (1, 7), str(tuple(one)))
    check("ответ из двух строк посчитан один раз", tuple(two) == (2, 16), str(tuple(two)))
    cp = C.LOGS / "copy" / "s2.jsonl"
    cp.parent.mkdir()
    cp.write_text(row(2, 9, "end_turn") + row(3, 4, "end_turn"), encoding="utf-8")
    C.read_log(c2, str(cp), 2)
    who = dict(c2.execute("SELECT id,session FROM messages").fetchall())
    check("копия не забирает чужое сообщение", who == {"m1": "s1", "m2": "s1", "m3": "s2"}, str(who))
    c2.close()
    C.DB, C.LOGS = keep

print("Задания на чужом сервере")
with tempfile.TemporaryDirectory() as d:
    keep, reply = (C.DB, C.ROOT), {}
    now, ago = C.utcnow(), lambda m: C.iso(C.utcnow() - dt.timedelta(minutes=m))
    job = lambda **k: {"name": "a", "label": "напоминания", "max_gap_minutes": 30, "last_run_at": ago(5), "ok": True, "error": None, "idle": None, **k}
    check("работает", C.remote_status(job(), now)[0] == "ok")
    check("ошибка", C.remote_status(job(ok=False, error="x"), now) == ("error", "x"))
    check("молчит, хотя прошлый запуск удачный", C.remote_status(job(last_run_at=ago(60)), now)[0] == "late")
    check("длительность словами", [C.lasting(x) for x in (75, 840, 856.4, 2000, 11520)] == ["75 мин", "14 ч", "14 ч 16 мин", "33 ч 20 мин", "8 дн."])
    check("не настроен, а не «успешно»", C.remote_status(job(idle="Google ещё не настроен"), now) == ("off", "Google ещё не настроен"))
    check("ни разу не запускался", C.remote_status(job(last_run_at=None, ok=None), now)[0] == "off")

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            good = self.headers.get("X-Desk-Key") == "k"
            self.send_response(200 if good else 401)
            self.end_headers()
            self.wfile.write(json.dumps(reply if good else {}).encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    C.DB, C.ROOT = pathlib.Path(d) / "t.db", pathlib.Path(d)
    r, c3 = {"id": "s", "url": f"http://127.0.0.1:{srv.server_port}/", "key_file": "k.key"}, C.db()
    count = lambda t: c3.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]

    def ask(at=0, **k):  # at: на сколько минут вперёд перевести часы сервера
        reply.update(now=ago(-at), jobs=[job(**k)])
        try:
            C.read_remote(c3, r)
        except RuntimeError as e:
            return str(e)

    check("без ключа не спрашивает", ask() is None and count("remote_jobs") == 0)
    (C.ROOT / "k.key").write_text("чужой".encode().hex())
    check("чужой ключ: понятная причина", ask() == "ключ не подошёл")
    (C.ROOT / "k.key").write_text("k\n")
    ask(), ask(ok=False, error="x"), ask(ok=False, error="x")
    check("один сбой записан один раз", count("remote_fails") == 1)
    ask(at=10), ask(at=20, last_run_at=ago(60))
    check("новый сбой записан отдельно", count("remote_fails") == 2 and c3.execute("SELECT status FROM remote_jobs").fetchone()[0] == "late")
    srv.shutdown(), srv.server_close()
    check("нет связи: причина есть, прошлые данные целы", "нет связи" in (ask() or "") and count("remote_jobs") == 1)
    c3.close()
    C.DB, C.ROOT = keep

print("\nВсё сошлось" if not failed else f"\nНе сошлось: {failed}")
sys.exit(bool(failed))

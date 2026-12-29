"""Проверка приёма с других машин:  python -X utf8 tests/fleet_check.py

Всё на временных базах, поддельных журналах и своём порту. Вашу базу, ~/.claude и пульт не трогает.
"""
import hashlib, http.client, json, os, pathlib, subprocess, sys, tempfile, threading, datetime as dt

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desk"))
import collect as C, agent, control, hub, view

failed = 0
def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(("  да   " if ok else "  НЕТ  ") + name + (f"  ({detail})" if detail else ""))


work = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
d = pathlib.Path(work.name)
HUB, AGENT = d / "hub" / "desk.db", d / "agent" / "agent.db"
HUB.parent.mkdir()
config, send, processes = C.config, agent.post, control.processes
C.APP_DIRS = []
C.CLAUDE = d / "claude"
C.LOGS = C.CLAUDE / "projects"
root = d / "root"

print("Ключи машин")
for name in ("ноутбук", "второй"):
    r = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "desk" / "newkey.py"), "--machine", name], env={**os.environ, "DESK_DB": str(HUB)}, capture_output=True)
made = {n: json.loads((HUB.parent / f"agent-{n}.json").read_text(encoding="utf-8")) for n in ("ноутбук", "второй")}
stored = (HUB.parent / "hub.json").read_text(encoding="utf-8")
key, key2 = made["ноутбук"]["key"], made["второй"]["key"]
check("на главном ПК только отпечаток", key not in stored and hashlib.sha256(key.encode()).hexdigest() in stored)
check("пока адрес не вписан, приём закрыт", json.loads(stored)["listen"] == "")

print("Шифрование обязательно вне Tailscale")
check("Tailscale, этот компьютер и https", all(map(agent.safe_address, ("http://100.101.1.2:8791", "http://127.0.0.1:1", "http://pc.tail1.ts.net:8791", "https://example.com"))))
check("обычная сеть и интернет без шифрования отклонены", not any(map(agent.safe_address, ("http://192.168.1.5:8791", "http://example.com", "http://100.0.0.1", "ftp://127.0.0.1"))))

print("Сборщик на второй машине")
now = C.utcnow()
log = C.LOGS / "proj" / "s-remote.jsonl"
(log.parent / "s-remote" / "subagents").mkdir(parents=True)
def row(i, **k):
    return json.dumps({"type": "assistant", "timestamp": C.iso(now), "cwd": str(root / "demo"), "entrypoint": "cli",
                       "message": {"id": f"m{i}", "model": "claude-opus-5-6", "stop_reason": "tool_use", "content": [], "usage": {"input_tokens": 1000, "output_tokens": 2000}}, **k}, separators=(",", ":")) + "\n"
ask = json.dumps({"type": "user", "timestamp": C.iso(now), "cwd": str(root / "demo"), "entrypoint": "cli", "message": {"content": "СЕКРЕТНАЯ переписка"}}, separators=(",", ":")) + "\n"
log.write_text(ask + row(1), encoding="utf-8")
(log.parent / "s-remote" / "subagents" / "agent-a1.jsonl").write_text(row(2), encoding="utf-8")
(C.CLAUDE / "sessions").mkdir()
(C.CLAUDE / "sessions" / "1.json").write_text(json.dumps({"pid": os.getpid(), "procStart": C.born(os.getpid()), "sessionId": "s-remote", "cwd": str(root / "demo"), "name": "Проба password=hunter2hunter2",
                                                        "status": "waiting", "waitingFor": "permission prompt", "startedAt": int(now.timestamp() * 1000), "version": "9.9.9", "entrypoint": "cli"}), encoding="utf-8")
control.processes = lambda: [{"pid": 1, "key": "1:1", "script": str(root / "demo" / "run.py"), "started": C.iso(now), "mb": 5, "ports": [8000], "self": False}]
own = agent.use({"project_roots": [str(root)]})
C.DB = AGENT
bodies = []
agent.post = lambda cfg, body: bodies.append(json.loads(json.dumps(body)))
first = agent.cycle({}, own, False)
wire = json.dumps(bodies, ensure_ascii=False)
check("собрано: сессия, два ответа и субагент", first == 4, str(first))
check("переписка, полные пути и ключи не уходят", not any(x in wire for x in ("СЕКРЕТНАЯ", "hunter2", str(d).replace("\\", "\\\\"), "1:1")), wire[:0])
check("повторно то же не отправляется", agent.cycle({}, own, False) == 0)
log.write_text(ask + row(1) + row(3), encoding="utf-8")
def down(cfg, body):
    raise RuntimeError("нет связи")
agent.post = down
try:
    agent.cycle({}, own, False)
except RuntimeError:
    pass
agent.post = lambda cfg, body: bodies.append(body)
check("без связи новое не теряется", agent.cycle({}, own, False) >= 1 and any(m["id"] == "m3" for m in bodies[-1]["rows"]["messages"]))

C.config, control.processes = config, processes
C.CLAUDE = d / "empty"
C.LOGS = C.CLAUDE / "projects"

print("Приём")
C.DB = HUB
con = C.db()
con.execute("INSERT INTO sessions(id,cwd,entrypoint,prompt_head,last,last_stop) VALUES('local','D:\\x','cli','моя',?, 'end_turn')", (C.iso(now),))
con.execute("INSERT INTO messages VALUES('mine','local',?,'claude-opus-5-6',1,0,0,0,1,0,0,0)", (C.iso(now),))
con.commit()
srv = hub.Server(("127.0.0.1", 0), hub.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_port}"
def status(body=b"{}", path="/ingest", key=key, method="POST"):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=30)
    c.request(method, path, body, {"Authorization": "Bearer " + key} if key else {})
    return c.getresponse().status
check("без ключа и с чужим ключом отказ", status(key="") == 401 and status(key="x" * 40) == 401)
check("другой адрес и чтение недоступны", status(path="/api/state") == 400 and status(method="GET") == 501)
check("мусор вместо данных", status(b"[1]") == 400 and status(b"{") == 400)
for body in bodies:
    send({"hub": url, "key": key}, body)
s = con.execute("SELECT * FROM session_machine").fetchall()
check("сессия помечена машиной и проектом", [tuple(x) for x in s] == [("s-remote", "ноутбук", "demo")], str([tuple(x) for x in s]))
count = lambda: tuple(con.execute("SELECT COUNT(*), SUM(output) FROM messages").fetchone())
check("токены дошли", count() == (4, 6001), str(count()))
send({"hub": url, "key": key}, bodies[0])
check("повторная посылка ничего не удваивает", count() == (4, 6001))

evil = {"rows": {"sessions": [{"id": "local", "last_stop": "error", "project": "чужой"}, {"id": "s-remote", "project": "подмена"}],
                 "messages": [{"id": "mine", "session": "local", "output": 10**9}, {"id": "new", "session": "local", "output": 5}, {"id": "m1", "session": "s-other", "output": 10**9}]}}
send({"hub": url, "key": key2}, evil)
mine = con.execute("SELECT last_stop FROM sessions WHERE id='local'").fetchone()[0]
check("сессию этого компьютера не переписать", mine == "end_turn" and count() == (4, 6001), f"{mine} {count()}")
check("чужую машину не переписать", con.execute("SELECT project FROM session_machine WHERE id='s-remote'").fetchone()[0] == "demo")

junk = {"sent": "вчера", "rows": {"sessions": [{"id": "j", "last": "никогда", "reported_usd": "много"}, "строка", {"id": 5}], "messages": {"не": "список"},
                                  "subagents": [{"id": "a", "session": "j", "started": "2026-99-99T00:00:00Z", "last": "x"}], "skill_uses": [{"id": "k", "session": "j"}]},
        "snapshot": {"open": [{"session": "j", "started": "x", "status": 7}], "programs": [{"mb": "x", "ports": "y"}], "tasks": [{"next": "x", "result": "x"}], "limits": {"at": "x"}}}
send({"hub": url, "key": key2}, junk)

print("Что видит страница")
send({"hub": url, "key": key}, bodies[-1])
st = view.state()
opened = {x["session"]: x for x in st["sessions"]}
x = opened.get("s-remote", {})
check("мусор не ломает страницу", "j" in opened)
check("чужая сессия ждёт вас, кнопок нет", x.get("status") == "waiting" and x.get("machine") == "ноутбук" and x.get("key") is None and x.get("open") is None)
check("расход по проекту и машине", any(p["name"] == "demo" and p["usd_other"] > 0 for p in st["projects"]) and any(m["name"] == "ноутбук" and m["usd_week"] > 0 for m in st["machines"]))
check("субагент идёт", [a["status"] for a in st["subagents"] if a["machine"] == "ноутбук"] == ["running"])
check("программа другой машины без кнопки", any(p.get("machine") == "ноутбук" and p["script"].endswith("run.py") and not p.get("key") for p in view.processes()["processes"]))
check("чужие запуски не выданы за местных агентов", not C.match_logs(con, {"folder": str(root)}))

con.execute("UPDATE machines SET seen=?", (C.iso(now - dt.timedelta(minutes=10)),))
con.commit()
st = view.state()
check("нет связи: сессии не «идут»", "s-remote" not in {x["session"] for x in st["sessions"]} and not next(m for m in st["machines"] if m["name"] == "ноутбук")["online"])
check("нет связи: субагент так и помечен", [a["status"] for a in st["subagents"] if a["machine"] == "ноутбук"] == ["lost"])
check("задачи планировщика другой машины", view.task_status({"state": "Ready", "result": 1, "last": None, "next": None}, now)[0] == "error")

hub_json = json.loads(stored)
del hub_json["machines"]["ноутбук"]
(HUB.parent / "hub.json").write_text(json.dumps(hub_json), encoding="utf-8")
check("отозванный ключ не действует сразу", status() == 401)

srv.shutdown(), srv.server_close()
con.close()
print("\nВсё сошлось" if not failed else f"\nНе сошлось: {failed}")
work.cleanup()
sys.exit(bool(failed))

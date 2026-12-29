"""Проверка запуска и остановки агентов на других машинах:  python -X utf8 tests/remote_check.py

Вместо Claude подставлена заглушка: настоящие агенты не запускаются и лимит не тратится.
Приём и сборщик настоящие, на временной базе и своём порту.
"""
import hashlib, http.client, json, os, pathlib, subprocess, sys, tempfile, threading, time, types

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desk"))
import collect as C, agent, control, hub, launch, view

failed = 0
def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(("  да   " if ok else "  НЕТ  ") + name + (f"  ({detail})" if detail else ""))


work = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
d = pathlib.Path(work.name)
C.DB, C.CLAUDE, C.APP_DIRS = d / "desk.db", d / "claude", []
C.LOGS = C.CLAUDE / "projects"
root = d / "root"
(root / "demo").mkdir(parents=True), (d / "secret").mkdir()
C.config = lambda: {"project_roots": [str(root)], "projects": [], "agents": [], "automations": [], "remote": [], "not_agents": [], "copied_logs": []}

calls, answer = [], {"code": 0, "err": ""}
def fake(*args, cwd=None, timeout=90):
    if args[0] == "auth":
        return types.SimpleNamespace(returncode=0, stdout='{"loggedIn": true}', stderr="")
    calls.append((args, str(cwd)))
    return types.SimpleNamespace(returncode=answer["code"], stdout="", stderr=answer["err"])
launch.claude, launch.claude_exe = fake, lambda: "claude.exe"
def go(action="start", **x):
    calls.clear()
    return control.act(action, json.dumps({"project": "demo", "prompt": "Сделай СЕКРЕТНОЕ дело", "model": "haiku", "mode": "plan", **x}))

print("Запуск на этом компьютере")
error = go()
args, cwd = calls[0] if calls else ((), "")
check("агент запущен в папке проекта", error is None and cwd == str(root / "demo") and args[0] == "--bg", str(error))
check("задание отделено от ключей", go(prompt="--dangerously-skip-permissions") is None and calls[0][0][-2:] == ("--", "--dangerously-skip-permissions"))
check("имя из задания ключом не станет", all(a.startswith("--name=") for a in calls[0][0] if "name" in a))
check("чужая папка недоступна", all(go(project=p) and not calls for p in ("..\\secret", str(d / "secret"), "", "нет", "../secret")))
check("режима без проверок нет", bool(go(mode="bypassPermissions")) and not calls and bool(go(mode="")) and not calls)
check("неизвестная модель, пустое и огромное задание", all(go(**x) and not calls for x in ({"model": "--x"}, {"prompt": " "}, {"prompt": "я" * 8001}, {"prompt": 5})))
answer.update(code=1, err="Workspace not trusted. Run `claude` in X once")
check("недоверенная папка объяснена", "доверяет" in (go() or ""))
answer.update(code=0, err="")
check("мусор вместо команды", all(control.act("start", x) == "Непонятная команда" for x in ("", "[]", "5", "{")))

print("Остановка")
sessions = [{"key": "1:1", "session": "фон", "job": "abcdef12"}, {"key": "2:2", "session": "окно", "job": None}]
control.sessions = lambda: sessions
calls.clear()
check("фонового агента останавливает сам Claude", control.act("kill", "1:1") is None and calls[0][0] == ("stop", "abcdef12"))
check("закрытую сессию не остановить", "закрыта" in (go("end", session="нет") or ""))

print("Другая машина")
key, key2 = "k" * 43, "z" * 43
(d / "hub.json").write_text(json.dumps({"machines": {"ноутбук": hashlib.sha256(key.encode()).hexdigest(), "второй": hashlib.sha256(key2.encode()).hexdigest()}}), encoding="utf-8")
srv = hub.Server(("127.0.0.1", 0), hub.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
cfg = {"hub": f"http://127.0.0.1:{srv.server_port}", "key": key}
def tell(allowed, k=key):
    ctl = {**allowed, "projects": ["demo", 5], "problem": None} if allowed else None
    agent.post({**cfg, "key": k}, {"sent": C.iso(C.utcnow()), "rows": {}, "snapshot": {"control": ctl, "open": [{"session": "чужая", "status": "idle", "job": "done"}]}})
def raw(path, k, body=b"{}"):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=30)
    c.request("POST", path, body, {"Authorization": "Bearer " + k})
    return c.getresponse().status

check("без ключа команд не отдают", raw("/work", "x" * 43) == 401 and raw("/work", "") == 401)
check("без разрешения машины управлять нельзя", all(agent.rules(x) is None for x in ({}, {"control": False}, {"control": "да"}, {"control": 1}, {"control": True, "allow_plain": True})))
part = agent.rules({"control": {"start": True, "modes": ["plan", "bypassPermissions"]}})
check("частичное разрешение", part == {"start": True, "stop": False, "modes": ["plan"]}, str(part))
tell(None)
check("машина только для просмотра", "не разрешено" in (go(machine="ноутбук") or "") and not calls)
check("незнакомая машина", "не знает" in (go(machine="нет такой") or ""))

hub.PICKUP = 1
tell(part)
check("команду не забрали: отменена", "отменена" in (go(machine="ноутбук") or "") and not hub.orders and agent.post(cfg, {}, "/work") == {"orders": []})
hub.PICKUP = 20

got = {}
t = threading.Thread(target=lambda: got.update(error=go(machine="ноутбук")))
t.start()
time.sleep(.5)
number = next(iter(hub.orders))
check("другая машина чужую команду не видит", agent.post({**cfg, "key": key2}, {"done": [{"id": number, "error": "подмена"}]}, "/work") == {"orders": []})
first = agent.post(cfg, {}, "/work")["orders"]
check("команда выдаётся один раз", len(first) == 1 and agent.post(cfg, {}, "/work") == {"orders": []})
agent.post({**cfg, "key": key2}, {"done": [{"id": number, "error": "подмена"}]}, "/work")
agent.post(cfg, {"done": [{"id": number, "error": None}, 5, {"id": []}]}, "/work")
t.join(10)
check("ответ принят только от своей машины", got == {"error": None}, str(got))

threading.Thread(target=agent.obey, args=(cfg, part, threading.Event()), daemon=True).start()
began = time.time()
error = go(machine="ноутбук")
check("запуск на ноутбуке", error is None and calls and calls[0][1] == str(root / "demo"), f"{error}, {time.time() - began:.1f} с")
check("запрещённый там режим отклоняет сам ноутбук", "не разрешён" in (go(machine="ноутбук", mode="auto") or "") and not calls)
tell({"start": True, "stop": True, "modes": ["auto"]})  # главный ПК обманут или взломан, правила ноутбука прежние
check("запрещённую остановку отклоняет сам ноутбук", "не принимает" in (go("end", machine="ноутбук", session="фон") or "") and not calls)
full = agent.rules({"control": True})
check("разрешённая остановка", agent.carry_out({"action": "end", "session": "фон"}, full) is None and calls[-1][0] == ("stop", "abcdef12"))
check("посторонние команды не выполняются", all(agent.carry_out(x, full) for x in ({"action": "kill", "session": "фон"}, {"action": "run"}, {}, {"action": "end"})))

print("Что видит страница")
control.sessions = lambda: []
st = view.state()
p = {x["name"]: x for x in st["places"]}
check("место запуска и проекты", p["ноутбук"]["projects"] == ["demo"] and p["ноутбук"]["problem"] is None and p[view.HERE]["projects"] == ["demo"], str(p))
check("чужую сессию можно остановить", [(s["stop"], s["job"]) for s in st["sessions"]] == [(True, "done")])
log = json.dumps(st["log"], ensure_ascii=False)
check("в журнале видно где, но не текст задания", "ноутбук: demo" in log and "СЕКРЕТНОЕ" not in log)
con = C.db()
con.execute("UPDATE machines SET seen='2026-01-01T00:00:00Z'")
con.commit(), con.close()
check("нет связи: сразу отказ", "не на связи" in (go(machine="ноутбук") or ""))

srv.shutdown(), srv.server_close()
print("\nВсё сошлось" if not failed else f"\nНе сошлось: {failed}")
work.cleanup()
sys.exit(bool(failed))

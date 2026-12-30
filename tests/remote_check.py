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
    if args[0] == "agents":
        return types.SimpleNamespace(returncode=0, stdout="[]", stderr="")
    calls.append((args, str(cwd)))
    if args[0] == "--resume" and answer.get("copies"):
        answer["copies"] -= 1
        return types.SimpleNamespace(returncode=0, stdout="\x1b[2mbackgrounded · \x1b[36mbbbbbbbb\x1b[0m", stderr="note: started a copy")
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
check("частичное разрешение", part == {"start": True, "stop": False, "talk": False, "modes": ["plan"]}, str(part))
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
check("разрешённая остановка", agent.carry_out({"action": "end", "session": "фон"}, full) == (None, None) and calls[-1][0] == ("stop", "abcdef12"))
check("посторонние команды не выполняются", all(agent.carry_out(x, full)[0] for x in ({"action": "kill", "session": "фон"}, {"action": "run"}, {}, {"action": "end"})))

print("Разговор с агентом")
control.sessions = lambda: []
A, B = "aaaaaaaa-1111-4111-8111-111111111111", "bbbbbbbb-2222-4222-8222-222222222222"
job = C.CLAUDE / "jobs" / "aaaaaaaa"
job.mkdir(parents=True), (C.CLAUDE / "sessions").mkdir(), (C.LOGS / "p").mkdir(parents=True)
(job / "state.json").write_text(json.dumps({"sessionId": A, "name": "Проба", "state": "done", "updatedAt": C.iso(C.utcnow()), "cwd": str(root / "demo")}), encoding="utf-8")
def opened(status):
    (C.CLAUDE / "sessions" / "1.json").write_text(json.dumps({"pid": os.getpid(), "sessionId": A, "status": status, "jobId": "aaaaaaaa"}), encoding="utf-8")
opened("idle")
say = lambda kind, content, **k: json.dumps({"type": kind, "message": {"content": content}, **k}, ensure_ascii=False)
token = "ghp_" + "a1B2" * 9
(C.LOGS / "p" / f"{A}.jsonl").write_text("\n".join([say("user", "Привет"), say("user", "<system-reminder>служебное"), say("user", "мета", isMeta=True), "мусор",
    say("assistant", [{"type": "thinking", "thinking": "мысль"}, {"type": "tool_use", "name": "Bash", "input": {"command": "dir"}}, {"type": "text", "text": f"Ключ {token} и \u202eобман"}])]), encoding="utf-8")
(C.LOGS / "p" / f"{B}.jsonl").write_text(say("user", "личная переписка"), encoding="utf-8")
x = control.talk({"session": A})
check("видны реплики и действия, служебное и мысли нет", [(i["who"], i["text"][:9]) for i in x["items"]] == [("you", "Привет"), ("step", "Bash: dir"), ("agent", "Ключ ghp_")], str(x))
check("подмена направления текста видна", "\u202e" not in x["items"][-1]["text"])
check("обычную сессию с пульта не прочитать", all("error" in control.talk({"session": s}) for s in (B, "..", None, 5, "*")))
trust = agent.rules({"control": {"start": True, "stop": True, "talk": True}})
check("без отдельного разрешения тексты не уходят", not full["talk"] and all(agent.carry_out({"action": a, "session": A, "text": "x"}, full)[0] for a in ("read", "reply", "decide")) and "jobs" in agent.snapshot(C.db(), C.config(), full) and agent.snapshot(C.db(), C.config(), full)["jobs"] == [])
far = agent.carry_out({"action": "read", "session": A}, trust)[1]
check("с другой машины ключи вырезаны", token not in json.dumps(far) and "***" in far["items"][-1]["text"])
calls.clear()
check("ответ продолжает тот же разговор", control.act("reply", json.dumps({"session": A, "name": "Проба", "text": "--да"})) is None and [c[0][:3] for c in calls] == [("stop", "aaaaaaaa"), ("--resume", A, "--bg")] and calls[1][0][-2:] == ("--", "--да") and calls[1][1] == str(root / "demo"), str(calls))
answer["copies"] = 1
check("копия разговора убрана, ответ отправлен заново", go("reply", session=A, text="x") is None and [c[0][0] for c in calls] == ["stop", "--resume", "stop", "rm", "--resume"] and calls[3][0] == ("rm", "bbbbbbbb"), str(calls))
opened("busy")
check("работающему агенту не пишем", "работает" in (go("reply", session=A, text="x") or "") and not calls)

print("Разрешения")
opened("waiting")
def question(tool, given, suggestions=()):
    p = subprocess.Popen([sys.executable, "-X", "utf8", "-c", f"import sys; sys.path.insert(0, r'{ROOT / 'desk'}'); sys.argv = ['ask.py', r'{launch.asks_folder()}']; import pathlib, collect as C; C.CLAUDE = pathlib.Path(r'{C.CLAUDE}'); import ask; ask.main()"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=0x08000000)
    p.stdin.write(json.dumps({"session_id": A, "tool_name": tool, "tool_input": given, "permission_suggestions": list(suggestions)}).encode()), p.stdin.close()
    for _ in range(60):
        found = launch.asks(A)
        if found:
            return p, launch.show(found[0])
        time.sleep(.1)
    raise SystemExit("Вопрос не появился")
def verdict(p):
    return json.loads(p.stdout.read())["hookSpecificOutput"]["decision"]
command = {"command": "echo " + "я" * 50}
p, q = question("Bash", command)
check("команда видна целиком", q["text"] == command["command"] and q["whole"])
check("пока ждёт решения, писать нельзя", "решения" in (go("reply", session=A, text="x") or ""))
check("чужой и неизвестный вопрос", all("закрыт" in (go("decide", session=s, ask=a, allow=True) or "") for s, a in ((B, q["id"]), (A, "нет"))) and len(launch.asks(A)) == 1)
check("разрешена ровно эта команда", go("decide", session=A, ask=q["id"], allow=True) is None and verdict(p) == {"behavior": "allow", "updatedInput": command})
check("второй раз не ответить", "закрыт" in (go("decide", session=A, ask=q["id"], allow=True) or ""))
p, q = question("Bash", {"command": "del"})
check("«да» только явное", go("decide", session=A, ask=q["id"], allow="false", text="не трогай") is None and (lambda v: v["behavior"] == "deny" and "не трогай" in v["message"])(verdict(p)))
p, q = question("Write", {"file_path": "a", "content": "я" * 30000})
check("длинный вопрос вслепую не разрешить", not q["whole"] and "целиком" in (go("decide", session=A, ask=q["id"], allow=True) or ""))
go("decide", session=A, ask=q["id"], allow=False), verdict(p)
p, q = question("Write", {"file_path": "a", "content": "b"}, [{"type": "setMode", "mode": "acceptEdits"}])
check("все правки сразу: только если режим там разрешён", "нельзя" in (agent.carry_out({"action": "decide", "session": A, "ask": q["id"], "allow": True, "edits": True}, {**trust, "modes": ["plan"]})[0] or ""))
check("все правки сразу", agent.carry_out({"action": "decide", "session": A, "ask": q["id"], "allow": True, "edits": True}, trust)[0] is None and verdict(p)["updatedPermissions"][0]["mode"] == "acceptEdits")
form = {"questions": [{"question": "Цвет?", "options": [{"label": "Синий"}]}]}
p, q = question("AskUserQuestion", form)
check("на вопрос нужен ответ", "Ответьте" in (go("decide", session=A, ask=q["id"], allow=True) or "") and q["questions"][0]["options"][0]["label"] == "Синий")
check("ответ на вопрос", go("decide", session=A, ask=q["id"], allow=True, answers={"Цвет?": "Зелёный", "лишнее": "x"}) is None and verdict(p)["updatedInput"] == {**form, "answers": {"Цвет?": "Зелёный"}})
check("после ответов ничего не осталось", not list(launch.asks_folder().iterdir()))
p, q = question("Bash", {"command": "x"})
p.kill(), p.wait()
check("вопрос умершего процесса не показывается", not launch.asks(A))

print("Разговор с другой машиной")
tell({"start": True, "stop": True, "modes": ["plan"]})
check("машина не разрешила: отказ сразу", "не разрешено" in control.talk({"machine": "ноутбук", "session": A}).get("error", ""))
tell({"start": True, "stop": True, "talk": True, "modes": ["plan"]})
check("обманутый пульт ничего не прочитает", "не принимает" in control.talk({"machine": "ноутбук", "session": A}).get("error", ""))
tell(trust, key2)
threading.Thread(target=agent.obey, args=({**cfg, "key": key2}, trust, threading.Event()), daemon=True).start()
x = control.talk({"machine": "второй", "session": A})
check("разговор пришёл с другой машины", [i["who"] for i in x.get("items", [])] == ["you", "step", "agent"] and token not in json.dumps(x), str(x)[:300])
base = C.DB.read_bytes() + (pathlib.Path(str(C.DB) + "-wal").read_bytes() if pathlib.Path(str(C.DB) + "-wal").exists() else b"")
check("тексты на главном ПК не сохранились", "обман".encode() not in base and "не трогай".encode() not in base)
check("мусор от машины не проходит", hub.talk({"items": [5, {"who": "x"}, {"who": "you", "text": 5}], "asks": [{"questions": "x", "whole": 1}], "state": 7})["items"] == [{"who": "you", "text": ""}])

print("Что видит страница")
control.sessions = lambda: []
st = view.state()
p = {x["name"]: x for x in st["places"]}
check("место запуска и проекты", p["ноутбук"]["projects"] == ["demo"] and p["ноутбук"]["problem"] is None and p[view.HERE]["projects"] == ["demo"], str(p))
check("чужую сессию можно остановить", (True, "done") in [(s["stop"], s["job"]) for s in st["sessions"]])
(C.CLAUDE / "sessions" / "1.json").unlink()
check("закончивший агент остаётся в списке", [(j["session"], j["machine"], j["project"]) for j in view.state()["recent"]] == [(A, None, "demo")], str(st["recent"])[:200])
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

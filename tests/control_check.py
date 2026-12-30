"""Проверка управления:  python -X utf8 tests/control_check.py

Работает на временной базе, своём процессе и временной задаче планировщика «ConnDeck-Proverka»,
которую сам создаёт и удаляет. Ваши задачи и процессы не трогает.
"""
import http.client, json, os, pathlib, subprocess, sys, tempfile, threading, time

ROOT = pathlib.Path(__file__).resolve().parent.parent
work = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["DESK_DB"], os.environ["DESK_PORT"] = os.path.join(work.name, "t.db"), "8799"
sys.path.insert(0, str(ROOT / "desk"))
import collect as C, control, fleet, server

failed, NAME = 0, "ConnDeck-Proverka"
def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(("  да   " if ok else "  НЕТ  ") + name + (f"  ({detail})" if detail else ""))


print("Кто может отдавать команды")
srv = server.Server(("127.0.0.1", 8799), server.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
def post(body=b'{"action":"kill","target":"1:1"}', **h):
    c = http.client.HTTPConnection("127.0.0.1", 8799, timeout=90)
    c.request("POST", "/api/action", body, {"Host": "127.0.0.1:8799", "Origin": "http://127.0.0.1:8799", "X-Desk-Token": server.TOKEN, **h})
    r = c.getresponse()
    return r.status, r.read().decode()
check("без ключа отказ", post(**{"X-Desk-Token": ""})[0] == 403)
check("чужой сайт получает отказ", post(Origin="http://evil.example")[0] == 403)
check("подменённый адрес получает отказ", post(Host="evil.example:8799", Origin="http://evil.example:8799")[0] == 403)
check("мусор вместо команды", post(b"[]")[0] == 400)
code, text = post(b'{"action":"run","target":"CCleaner 7"}')
check("задачу не из списка не запустить", code == 200 and "нет в agents.json" in text, text)
check("неизвестное действие", "Неизвестное" in post(b'{"action":"format","target":"D"}')[1])
srv.shutdown(), srv.server_close()

print("Программа, которая ведёт сессию")
real, real_sessions, real_open, ran = C.config, control.sessions, getattr(os, "startfile", None), []
exe, start = os.path.dirname(C.program(os.getpid())), pathlib.Path(work.name) / "start.cmd"
start.write_text("rem")
row = {"session": "s1", "pid": os.getpid(), "host": None, "job": None}
control.sessions, os.startfile = lambda: [row], lambda path, **k: ran.append(path)
try:
    C.config = lambda: {"launchers": [{"name": "Моя", "folder": exe, "open": str(start)}]}
    check("программа найдена", (control.launcher(row) or {}).get("name") == "Моя")
    check("у сессии приложения её нет", control.launcher({**row, "host": "local_1"}) is None)
    check("открывается только файл из agents.json", control.act("open", "s1") is None and ran == [str(start)], str(ran))
    check("чужую сессию не открыть", "закрыта" in (control.act("open", str(start)) or "") and len(ran) == 1)
    C.config = lambda: {"launchers": [{"name": "Моя", "folder": work.name, "open": str(start)}]}
    check("чужая программа не подходит", "не указана" in (control.act("open", "s1") or "") and len(ran) == 1)
finally:
    C.config, control.sessions, os.startfile = real, real_sessions, real_open

print("Остановка процесса")
script = pathlib.Path(work.name) / "proba.py"
script.write_text("import time; time.sleep(120)")
real = C.config
C.config = lambda: {"project_roots": [work.name], "projects": [], "automations": [{"task": NAME, "project": "x", "does": "x"}]}
p = subprocess.Popen([sys.executable, str(script)], creationflags=0x08000000)
other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], creationflags=0x08000000)
try:
    time.sleep(1)
    mine = [x for x in control.processes() if x["pid"] == p.pid]
    check("программа проекта видна", len(mine) == 1)
    check("чужой процесс не остановить", "уже нет" in (control.act("kill", f"{other.pid}:{C.born(other.pid)}") or "") and other.poll() is None)
    check("другое время рождения: отказ", bool(control.act("kill", f"{p.pid}:1")) and p.poll() is None)
    check("свой процесс остановлен", control.act("kill", mine[0]["key"]) is None and p.wait(10) is not None)
finally:
    p.kill(), other.kill()

print("Задача планировщика Windows")
make = "$t=New-ScheduledTaskTrigger -Once -At (Get-Date).AddDays(300); Register-ScheduledTask -TaskName $env:DESK_TASK -Action (New-ScheduledTaskAction -Execute $env:DESK_PYW -Argument '-c \"import time; time.sleep(60)\"') -Trigger $t | Out-Null"
def state():
    return control.powershell("(Get-ScheduledTask -TaskName $env:DESK_TASK).State", DESK_TASK=NAME).strip()
def becomes(want):
    for _ in range(10):
        if state() == want:
            return True
        time.sleep(.5)
    return False
control.powershell(make, DESK_TASK=NAME, DESK_PYW=str(pathlib.Path(sys.executable).with_name("pythonw.exe")))  # без окна
try:
    check("запуск", control.act("run", NAME) is None and becomes("Running"))
    check("остановка", control.act("stop", NAME) is None and becomes("Ready"))
    check("пауза", control.act("pause", NAME) is None and becomes("Disabled"))
    check("на паузе не запускается, причина видна", bool(control.act("run", NAME)))
    check("возобновление", control.act("resume", NAME) is None and becomes("Ready"))
finally:
    control.powershell("Unregister-ScheduledTask -TaskName $env:DESK_TASK -Confirm:$false", DESK_TASK=NAME)
con = C.db()
log = con.execute("SELECT action, ok FROM actions").fetchall()
check("каждое действие записано", len(log) == 13, str([tuple(x) for x in log]))
con.close()
C.config = real

print("Задачи, стек и секреты")
d = pathlib.Path(work.name) / "p"
(d / "issues").mkdir(parents=True)
for i, s in enumerate(["done", "in-progress", "ready-for-human", "ready-for-agent"]):
    (d / "issues" / f"{i}.md").write_text(f"# {i}: `Тикет`\n\nStatus: {s}\n", encoding="utf-8")
(d / "plan.md").write_text("- [x] a\n- [ ] **b** [c](http://x)\n  - [X] d\n## ✅ M1\n## 🔜 M2\n## Бэклог\n", encoding="utf-8")
(d / "package.json").write_text('{"dependencies": {"next": "1"}}')
t = fleet.tasks_of(d, {"tickets": "issues/*.md"})
check("тикеты", (t["done"], t["active"], t["you"], t["total"]) == (1, 1, 1, 4) and t["rest"][0] == ["you", "2: Тикет"], str(t["rest"]))
t = fleet.tasks_of(d, {"checklist": "plan.md"})
check("галочки", (t["done"], t["total"], t["rest"]) == (2, 3, [["open", "b c"]]), str(t["rest"]))
check("этапы", (lambda t: (t["done"], t["total"]))(fleet.tasks_of(d, {"milestones": "plan.md"})) == (1, 2))
check("стек по package.json", fleet.stack_of(d, fleet.tree(d), fleet.catalog()["stack"]) == ["Next.js"])
check("ключ из строки запуска не показывается", control.find_script(r'python "D:\P\app\main.py" --token SECRET', ["D:\\P"]) == r"D:\P\app\main.py")
cat = fleet.catalog()
check("в каталоге все группы на месте", set(cat["skills"]) <= set(cat["skill_groups"]) and {m["kind"] for m in cat["models"]} <= set(cat["model_kinds"]) and {s["group"] for s in cat["stack"]} <= set(cat["stack_groups"]))

import view
note, todo = view.explain(267014, "2026-12-28T19:50:50Z")
check("сбой задачи объяснён словами", "прервали" in note and "267014" in note and todo, note)
check("незнакомый код тоже показан", "(код 77)" in view.explain(77, None)[0])
print("\nВсё сошлось" if not failed else f"\nНе сошлось: {failed}")
work.cleanup()
sys.exit(bool(failed))

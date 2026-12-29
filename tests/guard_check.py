"""Проверка сторожевых функций:  python -X utf8 tests/guard_check.py

Копии базы, тревоги, уведомления и фильтр временных папок. Всё на временной базе,
уведомления не показываются, планировщик не меняется.
"""
import datetime as dt, os, pathlib, sqlite3, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desk"))
import collect as C, notify, view

failed = 0
def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(("  да   " if ok else "  НЕТ  ") + name + (f"  ({detail})" if detail else ""))


work = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
d = pathlib.Path(work.name)
C.DB = d / "t.db"
now = C.utcnow()

print("Копии базы")
con = C.db()
con.execute("INSERT INTO meta VALUES('проба','1')")
con.commit()
(d / "backups").mkdir()
for i in range(1, 10):
    (d / "backups" / f"desk-2020-01-0{i}.db").write_bytes(b"x")
(d / "backups" / "desk-before.db").write_bytes(b"x")
C.backup({"backup": {"keep": 3}})
names = sorted(p.name for p in (d / "backups").iterdir())
today = f"desk-{dt.date.today():%Y-%m-%d}.db"
check("копия за сегодня сделана, старые убраны", names == ["desk-2020-01-08.db", "desk-2020-01-09.db", today, "desk-before.db"], str(names))
x = sqlite3.connect(d / "backups" / today)
check("в копии те же данные", x.execute("SELECT value FROM meta WHERE key='проба'").fetchone() == ("1",))
x.close()
C.backup({"backup": {"folder": str(d / "other")}})
check("папку копий можно задать", (d / "other" / today).exists())

print("Тревоги")
said = "Current session: 2% used · 25m of 5h · resets Dec 31, 11:30pm (Europe/Paris)\nCurrent week (all models): 24% used · resets Jan 2, 4pm (Europe/Paris)\nCurrent week (Fable): 0% used"
eve = dt.datetime(2026, 12, 31, 12, tzinfo=dt.timezone.utc)
got = C.parse_usage(said, eve)
check("живые лимиты из /usage", (got["five_hour"], got["week"], got["models"]) == (2, 24, [{"name": "Fable", "used": 0, "reset": None}]))
check("сброс в следующем году", C.parse(got["week_reset"]).astimezone().year == 2027)
check("непонятный ответ не становится лимитом", C.parse_usage("Not logged in", eve) is None)
cfg = {"alerts": {"limit_five_hour": 80, "limit_week": 80, "usd_per_hour": 60}}
limits = lambda five, ago=0: {"at": C.iso(now - dt.timedelta(minutes=ago)), "five_hour": five, "week": 10}
ids = lambda *a: [x["id"] for x in view.alerts(*a, now)]
check("порог лимита", ids(cfg, limits(80), 0, []) == ["five_hour"] and ids(cfg, limits(79), 0, []) == [])
check("старый замер не тревожит", ids(cfg, limits(99, ago=180), 0, []) == [])
check("быстрый расход", ids(cfg, None, 61, []) == ["rate"] and ids(cfg, None, 59, []) == [])
agent = {"id": "a", "name": "А", "project": "П", "weekly_limit_usd": 5, "week_usd": 6}
check("недельный предел агента", ids(cfg, None, 0, [agent]) == ["agent:a"] and ids(cfg, None, 0, [{**agent, "weekly_limit_usd": None}]) == [])
check("без порогов тревог нет", ids({}, limits(99), 999, []) == [])

print("Уведомления")
shown = []
show = lambda title, body, url: shown.append(title)
empty = {"sessions": [], "agents": [], "automations": [], "alerts": [], "machines": []}
waiting = lambda *ids: {**empty, "sessions": [{"session": i, "status": "waiting", "agent": False, "name": i, "project": "П"} for i in ids]}
run = lambda state: notify.check(con, state, "u", show)
check("первый раз только запоминает", run(waiting("a")) == 0 and not shown)
run(waiting("a", "b"))
run(waiting("a", "b"))
check("о каждом случае один раз", shown == ["Ждёт вас: b"], str(shown))
run(empty)
run(waiting("b"))
check("новое ожидание сообщается снова", shown[-1] == "Ждёт вас: b" and len(shown) == 2)
shown.clear()
run(waiting(*"cdefgh"))
check("много сразу: три и общий счёт", len(shown) == 4 and "3" in shown[-1], str(shown))
shown.clear()
alert = {**empty, "alerts": [{"id": "rate", "name": "Расход", "note": "n"}]}
run(alert), run(empty), run(alert)
check("тревога у порога не повторяется", shown == ["Расход"], str(shown))
shown.clear()
run({**empty, "machines": [{"name": "Н", "online": False}]})
check("пропавшая машина", shown == ["Нет связи с машиной Н"])
def broken(*a):
    raise RuntimeError("нет")
try:
    notify.check(con, waiting("z"), "u", broken)
except RuntimeError:
    pass
shown.clear()
run(waiting("z"))
check("непоказанное не считается показанным", shown == ["Ждёт вас: z"])
con.close()

print("Временные папки")
cfg = {"ignore_folders": ["%TEMP%", "D:\\Work\\Temp"]}
check("временные скрыты", view.ignored(os.path.join(os.environ["TEMP"], "pult-check-1"), cfg) and view.ignored("D:\\Work\\Temp\\x\\y", cfg))
check("проекты видны", not view.ignored("D:\\Work\\Projects\\A", cfg) and not view.ignored("D:\\Work\\Temporary", cfg) and not view.ignored(None, cfg))

print("\nВсё сошлось" if not failed else f"\nНе сошлось: {failed}")
work.cleanup()
sys.exit(bool(failed))

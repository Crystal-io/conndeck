"""Сборщик на другой машине: читает то же, что пульт, и отправляет на главный ПК.

Настройка в data/agent.json (создаёт desk/newkey.py на главном ПК):
  {"hub": "http://100.x.y.z:8791", "key": "...", "project_roots": ["D:\\\\Projects"]}
Тексты переписки, начало первого сообщения и полные пути не отправляются.

Команды с главного ПК по умолчанию не принимаются. Разрешает их только эта машина, поле control в data/agent.json:
  true                                     запуск агентов в папках project_roots и остановка сессий Claude
  {"start": true, "stop": false, "modes": ["plan"]}   точнее: что можно и в каких режимах
  {"start": true, "stop": true, "talk": true}         ещё читать разговоры фоновых агентов, отвечать им и давать разрешения
Без talk тексты с этой машины не уходят; true его не включает.
Портов сборщик не открывает: он сам спрашивает главный ПК, нет ли команд, и каждую проверяет по своим правилам.

  python -X utf8 desk/agent.py             работать постоянно
  python -X utf8 desk/agent.py --setup     спросить про управление, проверить Claude и перезапустить сборщик
  python -X utf8 desk/agent.py --once      один проход
  python -X utf8 desk/agent.py --resend    отправить всё заново, например после замены базы на главном ПК
"""
import hashlib, ipaddress, json, os, pathlib, re, socket, subprocess, sys, threading, time, traceback, urllib.error, urllib.parse, urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import collect as C
import control, launch, view

EVERY, SLOW_EVERY, BATCH = 30, 300, 500
ASK_EVERY = 3  # секунд между вопросами «есть ли команды»
LOCK_PORT = 8792  # занятый порт на этой машине означает, что сборщик уже работает
TAILSCALE = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
SECRET = re.compile(r"sk-[\w-]{10,}|gh[pousr]_\w{20,}|eyJ[\w-]+\.[\w-]+\.[\w-]+|(?i:bearer|token|key|password|secret)(\s*[=:]\s*|\s+)\S{8,}|[\w+-]{40,}")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None  # ключ не должен уйти по чужому адресу


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)


def clean(value):
    """Убирает из текста похожее на ключи и путь домашней папки."""
    return SECRET.sub("***", value.replace(str(pathlib.Path.home()), "~")) if value else value


def safe_address(url, allow_plain=False):
    """Без шифрования шлём только на этот компьютер или по Tailscale."""
    u = urllib.parse.urlsplit(url)
    host = u.hostname or ""
    if u.scheme == "https":
        return True
    if u.scheme != "http":
        return False
    if allow_plain or host == "localhost" or host.endswith(".ts.net"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or any(ip in net for net in TAILSCALE)


def use(cfg):
    """Настройки этой машины вместо agents.json главного ПК."""
    own = {"project_roots": cfg.get("project_roots", []), "projects": [], "agents": [], "automations": [], "copied_logs": cfg.get("copied_logs", [])}
    C.config = lambda: own
    return own


def rules(cfg):
    """Что эта машина разрешает главному ПК; None: ничего, только просмотр."""
    x = cfg.get("control")
    if cfg.get("allow_plain"):  # команды только по шифрованной связи
        return None
    if x is True:
        return {"start": True, "stop": True, "talk": False, "modes": list(launch.MODES)}
    if not isinstance(x, dict):
        return None
    modes = x.get("modes", list(launch.MODES))
    return {"start": x.get("start") is True, "stop": x.get("stop") is True, "talk": x.get("talk") is True, "modes": [m for m in launch.MODES if isinstance(modes, list) and m in modes]}


def carry_out(x, allowed):
    """Одна команда с главного ПК. Возвращает (текст ошибки или None, ответ). Главному ПК на слово не верим: всё проверяем здесь."""
    try:
        action = x.get("action")
        if action == "start" and allowed["start"]:
            if x.get("mode") not in allowed["modes"]:
                raise launch.Refused("Этот режим прав на машине не разрешён")
            launch.start(x, allowed["talk"])
        elif action == "end" and allowed["stop"]:
            control.end(x.get("session"))
        elif action == "read" and allowed["talk"]:
            return None, tidy(launch.read(x.get("session")))
        elif action == "reply" and allowed["talk"]:
            launch.reply(x.get("session"), x.get("text"))
        elif action == "decide" and allowed["talk"]:
            launch.decide(x, allowed["modes"])
        else:
            raise launch.Refused("Эта машина такую команду не принимает")
    except launch.Refused as e:
        return clean(str(e)), None
    except subprocess.TimeoutExpired:
        return "Claude не ответил вовремя. Посмотрите в списке сессий, выполнена ли команда", None
    except Exception as e:
        traceback.print_exc()
        return clean(f"{type(e).__name__}: {e}"), None
    return None, None


def tidy(x):
    """Вырезает похожее на ключи из всего, что уйдёт на главный ПК."""
    return clean(x) if isinstance(x, str) else [tidy(v) for v in x] if isinstance(x, list) else {k: tidy(v) for k, v in x.items()} if isinstance(x, dict) else x


def obey(cfg, allowed, wake):
    """Спрашивает команды и выполняет по одной. Про потерю связи пишет основной цикл."""
    done, eager, waiting = [], 0, set()
    while True:
        try:
            orders = post(cfg, {"done": done}, "/work").get("orders", [])
            done = []
            for x in orders:
                error, result = carry_out(x, allowed)
                reading = x.get("action") == "read"
                reading or print(C.iso(C.utcnow()), "команда", str(x.get("action"))[:20], str(x.get("project") or x.get("session"))[:80] + ":", error or "выполнено", flush=True)
                done.append({"id": x.get("id"), "error": error, "result": result})
            now = {a["id"] for a in launch.asks()} if allowed["talk"] else set()
            if now != waiting or done and not reading:
                waiting = now
                wake.set()  # на пульте новое видно сразу, а не через полминуты
            if done:
                eager = time.time() + 60  # окно агента открыто: отвечаем быстрее
                continue
        except RuntimeError:
            time.sleep(10)
        except Exception:
            traceback.print_exc()
            time.sleep(60)
        time.sleep(1 if time.time() < eager else ASK_EVERY)


def rows_to_send(con, own):
    projects = view.Projects(own)
    yield from (("sessions", s["id"], {"id": s["id"], "project": projects.of(s["cwd"]), "error": clean(s["error"]),
                                       **{k: s[k] for k in ("entrypoint", "started", "last", "last_stop", "reported_usd", "is_copy")}})
                for s in con.execute("SELECT * FROM sessions"))
    for table in ("messages", "subagents", "skill_uses"):
        for r in con.execute(f"SELECT * FROM {table}"):
            row = dict(r)
            if table == "subagents":
                row["task"] = clean(row["task"])
            yield table, row["id"], row


def snapshot(con, own, allowed=None):
    projects, roots = view.Projects(own), own["project_roots"]
    version = {o.get("sessionId"): o.get("version") for o in C.open_sessions()}
    opened = control.sessions()
    tasks = [(t, _folder(t["action"], roots)) for t in con.execute("SELECT * FROM win_tasks")]
    ms = lambda v: C.iso(C.dt.datetime.fromtimestamp(v / 1000, C.dt.timezone.utc)) if v else None

    def relative(path):
        root = next((r for r in roots if C.inside(path, r)), None)
        return os.path.relpath(path, root) if root else os.path.basename(path)

    return {
        "open": [{"session": o["session"], "name": clean(o["name"]), "role": o["role"], "project": projects.of(o["cwd"]),
                  "status": o["status"], "job": (launch.job_state(o["job"])[0] or "working") if o["job"] else None, "waiting": o["waiting"], "started": ms(o["started"])} for o in opened],
        "programs": [{"project": projects.of(os.path.dirname(p["script"])), "script": relative(p["script"]), "started": p["started"], "mb": p["mb"], "ports": p["ports"]}
                     for p in control.processes() if not p["self"]],
        "tasks": [{"name": t["name"], "project": projects.of(folder), "state": t["state"], "result": t["result"], "last": t["last"], "next": t["next"]}
                  for t, folder in tasks if folder],
        "limits": C.plan_limits(),
        "version": max((v for v in version.values() if v), default=None),
        "control": {**allowed, "projects": sorted(launch.folders()), "problem": launch.problem()} if allowed else None,
        "jobs": [{"session": j["session"], "name": clean(j["name"]), "project": projects.of(j["cwd"]), "state": j["state"], "at": j["at"]} for j in launch.jobs().values()] if allowed and allowed["talk"] else [],
    }


def _folder(action, roots):
    """Папка проекта, на которую ссылается задача планировщика; None, если задача не из проектов."""
    low = (action or "").lower()
    for root in roots:
        at = low.find(root.lower().rstrip("\\/") + os.sep)
        if at >= 0:
            name = re.split(r"[\\/\"]", action[at + len(root.rstrip('\\/')) + 1:])[0]
            return os.path.join(root, name)
    return None


def post(cfg, body, path="/ingest"):
    q = urllib.request.Request(cfg["hub"].rstrip("/") + path, json.dumps(body, ensure_ascii=False).encode(),
                               {"Authorization": "Bearer " + cfg["key"], "Content-Type": "application/json"})
    try:
        with OPENER.open(q, timeout=60) as r:
            answer = json.loads(r.read(2**20) or b"{}")
            return answer if isinstance(answer, dict) else {}
    except urllib.error.HTTPError as e:
        raise RuntimeError({401: "ключ не подошёл"}.get(e.code, f"главный ПК ответил кодом {e.code}")) from None
    except OSError as e:
        raise RuntimeError(f"нет связи с главным ПК ({getattr(e, 'reason', e)})") from None


def cycle(cfg, own, slow, allowed=None):
    """Читает новое и отправляет изменившееся. Неотправленное уйдёт в следующий раз."""
    con = C.db()
    try:
        con.execute("CREATE TABLE IF NOT EXISTS sent(kind TEXT, id TEXT, mark TEXT, PRIMARY KEY(kind,id))")
        C.read_logs(con, own)
        if slow:
            C.read_windows(con)
        sent = {(x["kind"], x["id"]): x["mark"] for x in con.execute("SELECT * FROM sent")}
        todo = []
        for kind, key, row in rows_to_send(con, own):
            mark = hashlib.sha1(json.dumps(row, sort_keys=True).encode()).hexdigest()
            if sent.get((kind, key)) != mark:
                todo.append((kind, key, mark, row))
        now = snapshot(con, own, allowed)
        for i in range(0, max(len(todo), 1), BATCH):  # пустая посылка тоже нужна: по ней видно, что машина на связи
            part = todo[i:i + BATCH]
            rows = {}
            for kind, _, _, row in part:
                rows.setdefault(kind, []).append(row)
            post(cfg, {"sent": C.iso(C.utcnow()), "rows": rows, "snapshot": now})
            con.executemany("INSERT OR REPLACE INTO sent VALUES(?,?,?)", [x[:3] for x in part])
            con.commit()
        return len(todo)
    finally:
        con.close()


def setup(path, cfg):
    """Запускает человек на этой машине: update.cmd. С главного ПК включить управление нельзя."""
    now = rules(cfg)
    can = [text for key, text in (("start", "запускать агентов"), ("stop", "останавливать сессии"), ("talk", "читать разговоры агентов и отвечать им")) if now and now[key]]
    print("\nСейчас главный ПК может:", ", ".join(can) or "только смотреть")

    def asked(question):
        print("\n" + question)
        said = input("Введите да или нет и нажмите Enter: ").strip().lower()
        if said in ("да", "д", "yes", "y", "нет", "н", "no", "n"):
            return said[0] in "дy"
        print("Ответ не понят, оставляю как было.")

    run = asked(f"1. Разрешить запускать агентов Claude в папках {', '.join(cfg.get('project_roots', []))} и останавливать сессии?")
    if run is False:
        cfg["control"] = False
    elif run and not (now and now["start"] and now["stop"]):  # уже настроенные вручную режимы не расширяем
        cfg["control"] = {**(now or {}), "start": True, "stop": True}
    now = rules(cfg)
    if now and now["start"]:
        talk = asked("2. Разрешить читать разговоры фоновых агентов, отвечать им и разрешать их действия?\n   Тексты будут уходить на главный ПК, пока там открыто окно агента. Другие ваши сессии останутся закрытыми.")
        if talk is not None:
            cfg["control"] = {**now, "talk": talk}
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        control.powershell("$ErrorActionPreference='Stop'; Stop-ScheduledTask ConnDeck-Agent; Start-Sleep 2; Start-ScheduledTask ConnDeck-Agent")
        print("Сборщик перезапущен.")
    except launch.Refused:
        return print("Ответ записан, но сборщик не перезапущен. Включите его:  python -X utf8 desk\\autostart.py agent\nи перезагрузите компьютер.")
    allowed = rules(cfg)
    if allowed and allowed["start"]:
        bad = launch.problem()
        print("ГОТОВО. Агентов можно запускать с пульта." if not bad else f"\nОСТАЛОСЬ ОДНО: {bad}")
        if bad == launch.INSTALL:
            print("Установите его командой в PowerShell:  irm https://claude.ai/install.ps1 | iex\nЗатем войдите:  claude auth login")
    else:
        print("ГОТОВО. Пульт только показывает эту машину.")


def main():
    if sys.stdout is None:
        (C.ROOT / "data").mkdir(exist_ok=True)
        sys.stdout = sys.stderr = open(C.ROOT / "data" / "agent.log", "a", encoding="utf-8", buffering=1)
    path = C.ROOT / "data" / "agent.json"
    if not path.exists():
        sys.exit(f"Нет файла {path}. Создайте его на главном ПК: python -X utf8 desk/newkey.py --machine имя")
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    if not safe_address(cfg["hub"], cfg.get("allow_plain")):
        sys.exit("Адрес главного ПК без шифрования вне Tailscale: " + cfg["hub"])
    C.DB = pathlib.Path(os.environ.get("DESK_DB") or C.ROOT / "data" / "agent.db")
    own, allowed, wake = use(cfg), rules(cfg), threading.Event()
    if "--setup" in sys.argv:
        return setup(path, cfg)
    lock = socket.socket()
    if "--once" not in sys.argv:
        try:
            lock.bind(("127.0.0.1", LOCK_PORT))
        except OSError:
            return
    if "--resend" in sys.argv:
        con = C.db()
        con.execute("DROP TABLE IF EXISTS sent")
        con.commit()
        con.close()
    if allowed and "--once" not in sys.argv:
        threading.Thread(target=obey, args=(cfg, allowed, wake), daemon=True).start()
    last_slow, said = 0, None
    while True:
        try:
            slow = time.time() - last_slow > SLOW_EVERY
            n, problem = cycle(cfg, own, slow, allowed), None
            if slow:
                last_slow = time.time()
        except RuntimeError as e:
            n, problem = 0, str(e)
        except Exception as e:
            traceback.print_exc()
            n, problem = 0, f"{type(e).__name__}: {e}"
        if problem != said or "--once" in sys.argv:  # одна строка на изменение, а не на каждый проход
            print(C.iso(C.utcnow()), problem or f"связь есть, отправлено строк: {n}", flush=True)
            said = problem
        if "--once" in sys.argv:
            sys.exit(bool(problem))
        wake.wait(EVERY)
        wake.clear()


if __name__ == "__main__":
    main()

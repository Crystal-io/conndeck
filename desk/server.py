"""Местная страница ConnDeck: http://127.0.0.1:8790

Видна только с этого компьютера (данные с других машин принимает отдельный порт, см. hub.py). Меняет что-то только через POST /api/action, список действий в control.py.
Данные обновляет фоновый поток, модель он не вызывает.

  python -X utf8 desk/server.py            запустить
  python -X utf8 desk/server.py --open     запустить и открыть в браузере
"""
import ctypes, http.server, json, os, pathlib, secrets, sys, threading, time, traceback, webbrowser

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import collect, control, hub, notify, view

PORT = int(os.environ.get("DESK_PORT", 8790))
TOKEN = secrets.token_urlsafe(24)  # новый при каждом запуске; чужой сайт прочитать его не может
WEB = pathlib.Path(__file__).resolve().parent / "web"
FILES = {"/": ("index.html", "text/html"), "/app.css": ("app.css", "text/css"), "/app.js": ("app.js", "text/javascript")}
EVERY, SLOW_EVERY = 30, 300  # секунд: журналы и агенты; планировщик Windows и чужие серверы


BODY = 40_000  # байт: в команду помещается задание агенту
SHARE = 10  # секунд: вкладки и уведомления берут один готовый расчёт, а не считают каждый свой
computing = threading.Lock()
made = [0.0, None]  # когда посчитано и что


def current_state():
    with computing:
        if time.time() - made[0] > SHARE:
            made[1] = view.state()
            made[0] = time.time()
        return made[1]


def act(action, target):
    error = control.act(action, target)
    made[0] = 0.0  # после команды страница должна увидеть новое сразу
    return error


class Handler(http.server.BaseHTTPRequestHandler):
    def ours(self):
        # чужой сайт может подставить своё имя с адресом 127.0.0.1, поэтому сверяем заголовок Host
        return self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def reply(self, make):
        try:
            code, data = 200, make()
        except Exception as e:
            traceback.print_exc()
            code, data = 500, {"error": f"{type(e).__name__}: {e}"}
        self.answer(code, "application/json", json.dumps(data, ensure_ascii=False).encode())

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        good = self.ours() and self.headers.get("Origin") == "http://" + self.headers["Host"] and 0 < size < BODY
        if not good or not secrets.compare_digest(self.headers.get("X-Desk-Token") or "", TOKEN):
            self.close_connection = True
            # короткое тело дочитываем и отбрасываем: иначе Windows обрывает соединение раньше, чем дойдёт отказ
            if 0 < size < BODY:
                self.rfile.read(size)
            return self.answer(403, "application/json", json.dumps({"error": "Страница устарела, обновите её"}, ensure_ascii=False).encode())
        if self.path == "/api/talk":
            try:
                x = json.loads(self.rfile.read(size))
                assert isinstance(x, dict)
            except (ValueError, AssertionError):
                return self.answer(400, "application/json", b'{"error": "bad request"}')
            return self.reply(lambda: control.talk(x))
        if self.path != "/api/action":
            return self.answer(404, "text/plain", b"")
        try:
            x = json.loads(self.rfile.read(size))
            action, target = str(x["action"]), str(x["target"])
        except (ValueError, KeyError, TypeError):
            return self.answer(400, "application/json", b'{"error": "bad request"}')
        self.reply(lambda: {"error": act(action, target)})

    def do_GET(self):
        if not self.ours():
            return self.answer(403, "text/plain", "Нет доступа".encode())
        path = self.path.split("?")[0]
        if path == "/api/state":
            return self.reply(lambda: {**current_state(), "token": TOKEN})
        if path == "/api/processes":
            return self.reply(view.processes)
        if path in FILES:
            name, kind = FILES[path]
            return self.answer(200, kind, (WEB / name).read_bytes())
        self.answer(404, "text/plain", "Нет такой страницы".encode())

    def answer(self, code, kind, body):
        self.send_response(code)
        for k, v in {"Content-Type": f"{kind}; charset=utf-8", "Content-Length": str(len(body)), "Cache-Control": "no-store",
                     "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                     "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'"}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class Server(http.server.ThreadingHTTPServer):
    allow_reuse_address = False  # иначе в Windows два сервера молча займут один порт
    daemon_threads = True


def tell(url):
    """Уведомления Windows о новом. Их сбой не должен мешать сбору данных."""
    if not collect.config().get("alerts", {}).get("notifications"):
        return
    state = current_state()
    con = collect.db()
    try:
        notify.check(con, state, url)
    finally:
        con.close()


def keep_limits():
    """Отдельно от сбора: на занятом компьютере команда идёт минуту и дольше, остальные данные её не ждут."""
    while True:
        try:
            con = collect.db()
            try:
                collect.read_usage(con)
            finally:
                con.close()
        except Exception as e:  # на странице остаётся прошлый замер с его временем
            print(collect.iso(collect.utcnow()), "лимиты:", type(e).__name__, str(e)[-120:], flush=True)
        time.sleep(SLOW_EVERY)


def keep_fresh():
    last_slow = 0
    while True:
        try:
            slow = time.time() - last_slow > SLOW_EVERY
            collect.collect(slow)
            if slow:
                last_slow = time.time()
            tell(f"http://127.0.0.1:{PORT}/")
        except Exception:
            traceback.print_exc()
        time.sleep(EVERY)


if __name__ == "__main__":
    if sys.stdout is None:  # запуск без окна: ошибки пишем в файл
        collect.DB.parent.mkdir(exist_ok=True)
        sys.stdout = sys.stderr = open(collect.DB.parent / "desk.log", "a", encoding="utf-8", buffering=1)
    url = f"http://127.0.0.1:{PORT}/"
    try:
        srv = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        if "--quiet" not in sys.argv:  # так пульт запускает автозапуск каждые 5 минут
            print("Страница уже запущена:", url)
        srv = None
    if "--open" in sys.argv:
        webbrowser.open(url)
    if srv:
        # планировщик запускает задачи с пониженным приоритетом: на занятом процессоре страница тогда отвечает минутами
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), 0x20)  # обычный
        collect.db().close()  # базу создаёт один поток: два сразу мешают друг другу при первом запуске
        threading.Thread(target=keep_fresh, daemon=True).start()
        threading.Thread(target=keep_limits, daemon=True).start()
        hub.start()
        print("ConnDeck:", url, flush=True)
        srv.serve_forever()

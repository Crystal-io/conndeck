"""Новый ключ для чужого сервера из раздела remote:  python -X utf8 desk/newkey.py мой-сервер

Ключ остаётся в data/ на этом компьютере, на экран выводится только его отпечаток.
Отпечаток вписывают в код сервера: он сверяет с ним заголовок X-Desk-Key.

Ключ для своей машины, с которой пульт будет принимать данные:  python -X utf8 desk/newkey.py --machine ноутбук
Отпечаток попадёт в data/hub.json, а в data/agent-<имя>.json будет готовая настройка для той машины.
"""
import hashlib, json, re, secrets, sys

import collect as C
import hub


def machine(name):
    if not re.fullmatch(r"[\w .-]{1,40}", name):
        sys.exit("Имя машины: буквы, цифры, пробел, точка, дефис, не длиннее 40 знаков")
    x = hub.settings()
    path = C.DB.parent / "hub.json"
    if not x and path.exists():
        sys.exit(f"Не читается {path}: исправьте его, чтобы не потерять ключи других машин")
    known = x.setdefault("machines", {})
    if name in known and "--replace" not in sys.argv:
        sys.exit("Такая машина уже есть. Чтобы сменить ключ, добавьте --replace")
    key = secrets.token_urlsafe(32)
    known[name] = hashlib.sha256(key.encode()).hexdigest()
    x.setdefault("listen", "")
    x.setdefault("port", hub.PORT)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(x, ensure_ascii=False, indent=2), encoding="utf-8")
    out = path.parent / f"agent-{name}.json"
    address = x["listen"] or "АДРЕС-ГЛАВНОГО-ПК-В-TAILSCALE"
    out.write_text(json.dumps({"hub": f"http://{address}:{x['port']}", "key": key, "project_roots": ["D:\\Projects"]}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Настройка для машины: {out}\nПеренесите её туда как data/agent.json и удалите здесь.")
    if not x["listen"]:
        print(f"Приём ещё закрыт: впишите в {path} поле listen (адрес этого компьютера в Tailscale) и перезапустите пульт.")


if "--machine" in sys.argv:
    at = sys.argv.index("--machine") + 1
    sys.exit(machine(sys.argv[at] if at < len(sys.argv) else ""))

r = next((r for r in C.config().get("remote", []) if r["id"] == sys.argv[-1]), None)
if not r:
    sys.exit("Укажите id из раздела remote в agents.json")
path = C.ROOT / r["key_file"]
if path.exists() and "--replace" not in sys.argv:
    sys.exit(f"Ключ уже есть: {path}. Чтобы сменить его, добавьте перед id --replace")
key = secrets.token_urlsafe(32)
path.parent.mkdir(exist_ok=True)
path.write_text(key, encoding="utf-8")
print("SHA-256:", hashlib.sha256(key.encode()).hexdigest())

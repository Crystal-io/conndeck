"""Обзор папок проектов: задачи, git, стек, скиллы и модели. Только чтение.

Общие описания в desk/catalog.json, личные в catalog.json личной папки. Всё остальное видно по самим папкам.
"""
import collections, concurrent.futures, fnmatch, json, os, pathlib, re, shutil, subprocess

import collect as C

SKIP = {"node_modules", ".git", ".venv", "venv", "dist", "build", ".next", ".expo", ".astro", ".wrangler", "__pycache__", "worktrees", "_secrets", ".secrets", "secrets"}
WEIGHTS = (".gguf", ".safetensors", ".ckpt", ".bin", ".pt", ".onnx")
BIG = 50 * 2**20
TICKET = {"done": "done", "in-progress": "active", "ready-for-human": "you", "needs-info": "you"}
MARK = {"✅": "done", "🟡": "active"}
OPEN_SHOWN = 40


def merged(base, own):
    """Личное дополняет общее: словари сливаются, списки продолжаются, остальное заменяется."""
    if isinstance(base, dict) and isinstance(own, dict):
        return {**base, **{k: merged(base[k], v) if k in base else v for k, v in own.items()}}
    if isinstance(base, list) and isinstance(own, list):
        return base + [x for x in own if x not in base]
    return own


def catalog():
    return merged(json.loads((C.ROOT / "desk" / "catalog.json").read_text(encoding="utf-8")), C.settings("catalog.json"))


def read(path, size=-1):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read(size)


def folders(cfg):
    out = {p["name"]: pathlib.Path(p["folder"]) for p in cfg["projects"]}
    for root in cfg["project_roots"]:
        for d in sorted(pathlib.Path(root).iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                out[d.name] = d
    return {k: v for k, v in out.items() if v.is_dir()}


def tree(top, depth=3):
    """Все файлы и папки не глубже depth, без чужого кода: [(глубина, путь через /)]."""
    out, todo = [], [(top, "", 1)]
    while todo:
        folder, rel, level = todo.pop()
        try:
            items = list(os.scandir(folder))
        except OSError:
            continue
        for x in items:
            out.append((level, rel + x.name))
            if x.is_dir(follow_symlinks=False) and level < depth and x.name not in SKIP and x.name != ".claude":
                todo.append((x.path, rel + x.name + "/", level + 1))
    return out


# ------------------------------------------------------------------ задачи

def clean(text):
    return re.sub(r"\s+", " ", re.sub(r"[*`#]|\]\([^)]*\)|\[", "", text)).strip()[:140]


def tasks_of(folder, src):
    """Считает задачи одного источника: тикеты, галочки или этапы дорожной карты."""
    items = []
    if "tickets" in src:
        for f in sorted(folder.glob(src["tickets"])):
            head = read(f, 1500)
            st = re.search(r"^\**(?:Status|Статус)\**:\**\s*([\w-]+)", head, re.M | re.I)
            title = re.search(r"^# (.+)$", head, re.M)
            items.append((TICKET.get(st[1].lower() if st else "", "open"), title[1] if title else f.stem))
        source = src["tickets"]
    elif "checklist" in src:
        source = src["checklist"]
        items = [("done" if x[0] != " " else "open", x[1]) for x in re.findall(r"^\s*[-*] \[([ xX])\] (.+)$", read(folder / source), re.M)]
    else:
        source = src["milestones"]
        items = [(MARK.get(x[0], "open"), x[1]) for x in re.findall(r"^## (✅|🟡|🔜|⏳)\s*(.+)$", read(folder / source), re.M)]
    n = collections.Counter(k for k, _ in items)
    order = {"you": 0, "active": 1, "open": 2}
    rest = sorted((x for x in items if x[0] != "done"), key=lambda x: order[x[0]])
    return {"label": src.get("label"), "source": source, "total": len(items), "done": n["done"], "active": n["active"], "you": n["you"],
            "rest": [[k, clean(t)] for k, t in rest[:OPEN_SHOWN]]}


# ------------------------------------------------------------------ git

def git(folder):
    if not (folder / ".git").exists():  # бывает, что репозитории лежат на уровень ниже
        inner = [x for x in (git(d) for d in folder.iterdir() if (d / ".git").exists()) if x and x["at"]]
        if not inner:
            return None
        return {**max(inner, key=lambda x: x["at"]), "dirty": sum(x["dirty"] for x in inner)}
    def run(*a):  # без блокировок: рядом могут работать агенты
        r = subprocess.run(["git", "--no-optional-locks", "-C", str(folder), *a], capture_output=True, timeout=20, creationflags=0x08000000)
        return r.stdout.decode("utf-8", "replace").strip()
    at, _, text = run("log", "-1", "--format=%cI|%s").partition("|")
    return {"branch": run("branch", "--show-current") or None, "dirty": len(run("status", "--porcelain").splitlines()),
            "at": C.iso(C.parse(at)) if at else None, "text": text[:120]}


# ------------------------------------------------------------------ стек

def stack_of(folder, files, rules):
    npm, pip = set(), ""
    for _, rel in files:
        name = rel.rsplit("/", 1)[-1]
        try:
            if name == "package.json":
                d = json.loads(read(folder / rel))
                npm |= {*(d.get("dependencies") or {}), *(d.get("devDependencies") or {})}
            elif fnmatch.fnmatch(name, "requirements*.txt"):
                pip += read(folder / rel).lower() + "\n"
        except (OSError, ValueError):
            pass
    pips = {re.split(r"[^\w.-]", line.strip())[0] for line in pip.splitlines()}
    def has(rule):
        if npm & set(rule.get("npm", [])) or pips & set(rule.get("pip", [])):
            return True
        for pat in rule.get("files", []):
            for level, rel in files:
                if "*" in pat:
                    if level <= 2 and fnmatch.fnmatch(rel.rsplit("/", 1)[-1], pat):
                        return True
                elif rel == pat or rel.endswith("/" + pat):
                    return True
        return False
    return [r["name"] for r in rules if has(r)]


# ------------------------------------------------------------------ скиллы и роли

def front(path):
    """Описание из шапки файла скилла или роли."""
    m = re.search(r"^description:\s*(.*?)(?=^[\w-]+:|^---)", read(path, 6000), re.S | re.M)
    text = re.sub(r"\s+", " ", m[1]).strip(" \"'>|") if m else ""
    return text if len(text) <= 160 else text[:157].rsplit(" ", 1)[0] + "…"


def skill_places(dirs):
    """[(имя, файл, проект или None, если скилл доступен везде)]"""
    out = []
    def add(base, project):
        out.extend((f.parent.name, f, project) for f in sorted(base.glob("*/SKILL.md")))
    add(C.CLAUDE / "skills", None)
    for d in (C.CLAUDE / "skills" / "synced").glob("*"):
        add(d, None)
    for d in (C.CLAUDE / "plugins" / "synced").glob("*/*"):
        add(d / "skills", None)
    try:
        for places in json.loads(read(C.CLAUDE / "plugins" / "installed_plugins.json"))["plugins"].values():
            for p in places:
                add(pathlib.Path(p["installPath"]) / "skills", None if p.get("scope") == "user" else pathlib.Path(p.get("projectPath") or "?").name)
    except (OSError, ValueError, KeyError):
        pass
    for name, d in dirs.items():
        for sub in (".claude", ".agents", "*/.claude"):
            for x in d.glob(sub + "/skills"):
                add(x, name)
    return out


def skills_and_roles(dirs, cat):
    known = {n: (g, text) for g, x in cat["skills"].items() for n, text in x.items()}
    skills = {}
    for name, f, project in skill_places(dirs):
        s = skills.setdefault(name, {"name": name, "group": known.get(name, ("Без описания",))[0], "does": known[name][1] if name in known else front(f), "everywhere": False, "projects": []})
        if project is None:
            s["everywhere"] = True
        elif project not in s["projects"]:
            s["projects"].append(project)
    roles = {}
    for project, d in dirs.items():
        for sub in (".claude", "*/.claude"):
            for f in sorted(d.glob(sub + "/agents/*.md")):
                r = roles.setdefault(f.stem, {"name": f.stem, "does": front(f), "projects": []})
                if project not in r["projects"]:
                    r["projects"].append(project)
    return sorted(skills.values(), key=lambda s: s["name"]), list(roles.values())


# ------------------------------------------------------------------ местные модели

def weigh(path):
    p = pathlib.Path(path)
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else 0


def models(cat):
    out, listed = [], [x for m in cat["models"] for x in m["paths"]]
    for m in cat["models"]:
        size = sum(weigh(x) for x in m["paths"])
        out.append({**{k: m[k] for k in ("name", "kind", "does", "projects", "state")}, "path": m["paths"][0], "bytes": size, **({} if size else {"state": "missing"})})
    for top in cat["model_folders"]:
        for base, dirs, files in os.walk(top):
            dirs[:] = [d for d in dirs if d not in cat["model_skip"]]
            for f in files:
                p = os.path.join(base, f)
                if f.lower().endswith(WEIGHTS) and not any(C.inside(p, x) for x in listed) and os.path.getsize(p) > BIG:
                    out.append({"name": f, "kind": "Модель без описания", "does": "Лежит на диске, но в catalog.json её нет", "projects": [], "state": "untested", "path": p, "bytes": os.path.getsize(p)})
    disks = {}
    for top in cat["model_folders"]:
        if os.path.isdir(top):
            disks[top[:2]] = shutil.disk_usage(top).free
    return out, disks


# ------------------------------------------------------------------ всё вместе

def scan(cfg):
    cat, dirs = catalog(), folders(cfg)

    def one(item):
        name, folder = item
        about, files, problems, tasks = cat["projects"].get(name, {}), tree(folder), [], []
        for src in about.get("tasks", []):
            try:
                tasks.append(tasks_of(folder, src))
            except OSError:
                problems.append("не найден список задач " + next(v for k, v in src.items() if k != "label"))
        try:
            g = git(folder)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            g = None
        return {"name": name, "folder": str(folder), "does": about.get("does"), "tasks": tasks, "git": g, "problems": problems,
                "stack": stack_of(folder, files, cat["stack"]), "pult": any(r.rsplit("/", 1)[-1] == ".ai-sdlc.json" for n, r in files if n <= 2)}

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        projects = list(pool.map(one, dirs.items()))
    skills, roles = skills_and_roles(dirs, cat)
    local, disks = models(cat)
    stack = [{"name": r["name"], "group": r["group"], "does": r["does"], "projects": [p["name"] for p in projects if r["name"] in p["stack"]]} for r in cat["stack"]]
    return {"projects": projects, "skills": skills, "roles": roles, "models": local, "disks": disks, "stack": [x for x in stack if x["projects"]]}

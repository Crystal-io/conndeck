"""Сторож разрешений: Claude запускает его сам, когда агенту нужно ваше решение (событие PermissionRequest).

Кладёт вопрос в папку data/asks и ждёт ответа с пульта. Пока ответа нет, агент стоит.
Ответить можно и в терминале с агентом: тогда Claude этот процесс закрывает.
При любой ошибке молчит, и решение остаётся за обычным окном Claude.

  python desk/ask.py ПАПКА    (вопрос приходит на вход, решение уходит на выход)
"""
import json, os, pathlib, secrets, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import collect as C


def main():
    folder = pathlib.Path(sys.argv[1])
    x = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    folder.mkdir(parents=True, exist_ok=True)
    number = secrets.token_hex(8)
    question, answer = folder / f"{number}.json", folder / f"{number}.answer"
    row = {"id": number, "session": x["session_id"], "tool": x["tool_name"], "input": x.get("tool_input") or {}, "at": C.iso(C.utcnow()), "pid": os.getpid(), "born": C.born(os.getpid()),
           "edits": any(s.get("type") == "setMode" and s.get("mode") == "acceptEdits" for s in x.get("permission_suggestions") or [])}
    draft = folder / f"{number}.tmp"
    draft.write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
    os.replace(draft, question)  # пульт не увидит недописанный вопрос
    try:
        checked = time.time()
        while not answer.exists():
            time.sleep(.4)
            if time.time() - checked > 15:
                checked = time.time()
                if not any(o["sessionId"] == row["session"] for o in C.open_sessions()):
                    return  # агента уже нет, спрашивать некому
        decision = json.loads(answer.read_text(encoding="utf-8"))
        sys.stdout.buffer.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}).encode())
    finally:
        question.unlink(missing_ok=True)
        answer.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass

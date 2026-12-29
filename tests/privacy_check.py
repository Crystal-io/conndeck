"""Нет ли личного в том, что уйдёт в публичный репозиторий:  python -X utf8 tests/privacy_check.py

Смотрит все файлы и всю историю git: тексты, имена файлов, сообщения и почту авторов.
Личные слова берёт из my/private_words.txt, по одному в строке. Сам этот список в git не попадает.
Запускается и перед каждым git push, если один раз выполнить: git config core.hooksPath .githooks
"""
import os, pathlib, re, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORDS = pathlib.Path(os.environ.get("CONNDECK_SETTINGS") or ROOT / "my") / "private_words.txt"
ALWAYS = {"ключ": r"sk-[A-Za-z0-9-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|eyJ[\w-]{10,}\.[\w-]{10,}\.",
          "почта": r"[\w.+-]+@(?!users\.noreply\.github\.com|anthropic\.com)[\w-]+\.(?:com|ru|net|org|io|dev)\b",
          "папка пользователя": r"[A-Za-z]:\\+Users\\+(?!Public)[\w.]+"}


def git(*a):
    return subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, check=True).stdout.decode("utf-8", "replace")


words = [w.strip() for w in WORDS.read_text(encoding="utf-8-sig").splitlines() if w.strip()] if WORDS.exists() else []
rules = {**ALWAYS, **({"личное слово": "|".join(map(re.escape, words))} if words else {})}
places = {f: (ROOT / f).read_text(encoding="utf-8", errors="replace") for f in git("ls-files", "-co", "--exclude-standard", "-z").split("\0") if f and (ROOT / f).is_file()}
places["имена файлов"] = "\n".join(places)
if subprocess.run(["git", "-C", str(ROOT), "rev-parse", "-q", "--verify", "HEAD"], capture_output=True).returncode == 0:
    places["история git"] = git("log", "--all", "-p", "--format=%an <%ae>%n%cn <%ce>%n%B")
found = [(where, name, m[0]) for where, text in places.items() for name, rule in rules.items() for m in re.finditer(rule, text, re.I)]
for where, name, what in sorted(set(found)):
    print(f"  НЕТ  {where}: {name}: {what}")
if not words:
    print(f"  Списка личных слов нет ({WORDS}), проверены только ключи, почта и папки пользователя")
print(f"\nНайдено личного: {len(set(found))}" if found else f"\nЛичного не найдено, слов в списке: {len(words)}")
sys.exit(bool(found))

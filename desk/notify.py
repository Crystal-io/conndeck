"""Уведомления Windows о том, что требует вас. Приходят и без открытой вкладки.

Что считать требующим внимания, совпадает с «Мостиком» (problemsOf в app.js), плюс пропавшие машины.
О каждом случае одно уведомление; что уже показано, хранится в базе и переживает перезапуск.
"""
import datetime as dt, json

import collect as C
import control

QUIET = dt.timedelta(hours=3)  # тревога по расходу колеблется у порога, о ней не напоминаем чаще
APP = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"  # от чьего имени показывать
# тексты передаются через переменные окружения и вставляются узлами XML: в команду и разметку они не попадают
TOAST = r"""$ErrorActionPreference='Stop'
[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]|Out-Null
$x=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$t=$x.GetElementsByTagName('text')
$t.Item(0).AppendChild($x.CreateTextNode($env:DESK_TITLE))|Out-Null
$t.Item(1).AppendChild($x.CreateTextNode($env:DESK_BODY))|Out-Null
$x.DocumentElement.SetAttribute('launch',$env:DESK_URL)
$x.DocumentElement.SetAttribute('activationType','protocol')
$n=[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:DESK_APP)
$off="$($n.Setting)"  # пока приложение ни разу ничего не показывало, Windows не отвечает: это не запрет
if($off -and $off -ne 'Enabled'){[Console]::Error.WriteLine('Windows notifications are off: '+$off); exit 1}
$n.Show([Windows.UI.Notifications.ToastNotification]::new($x))"""


def toast(title, body, url):
    control.powershell(TOAST, DESK_TITLE=title[:120], DESK_BODY=body[:200], DESK_URL=url, DESK_APP=APP)


def problems(state):
    """{ключ случая: (заголовок, пояснение)}"""
    out = {}
    place = lambda x: " · ".join(v for v in (x.get("project"), x.get("machine")) if v)
    for s in state["sessions"]:
        if s["status"] == "waiting" and not s["agent"]:
            out[f"wait:{s['session']}"] = ("Ждёт вас: " + s["name"], place(s))
    for a in state["agents"]:
        if a["status"] == "waiting" or a["broken"]:
            out[f"agent:{a['id']}:{a['status']}"] = (("Ждёт вас: " if a["status"] == "waiting" else "Сбой: ") + a["name"], "\n".join(filter(None, [a["project"], a["note"]])))
    for a in state["automations"]:
        if a["broken"]:
            out[f"auto:{a.get('machine')}:{a['project']}:{a['name']}:{a['status']}"] = ("Сбой: " + a["name"], "\n".join(filter(None, [place(a), a["note"]])))
    for a in state["alerts"]:
        out["alert:" + a["id"]] = (a["name"], a["note"])
    for m in state["machines"]:
        if not m["online"]:
            out[f"lost:{m['name']}"] = ("Нет связи с машиной " + m["name"], "Данные с неё не приходят")
    return out


def check(con, state, url, show=toast):
    """Показывает новые случаи. Первый раз только запоминает то, что уже есть."""
    now, found = C.utcnow(), problems(state)
    row = con.execute("SELECT value FROM meta WHERE key='notified'").fetchone()
    seen = json.loads(row["value"]) if row else None
    new = [found[k] for k in found if seen is not None and k not in seen]
    for title, body in new[:3]:
        show(title, body, url)
    if len(new) > 3:
        show(f"И ещё требуют внимания: {len(new) - 3}", "Откройте ConnDeck", url)
    keep = {k: at for k, at in (seen or {}).items() if k.startswith("alert:") and now - C.parse(at) < QUIET}
    con.execute("INSERT OR REPLACE INTO meta VALUES('notified',?)", (json.dumps({**keep, **dict.fromkeys(found, C.iso(now))}, ensure_ascii=False),))
    con.commit()
    return len(new)

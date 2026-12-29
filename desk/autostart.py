"""Автозапуск в планировщике Windows: при входе в систему и проверка каждые 5 минут, что программа жива.

  python -X utf8 desk/autostart.py server            пульт (главный ПК)
  python -X utf8 desk/autostart.py agent             сборщик (другая машина)
  python -X utf8 desk/autostart.py server --remove   убрать
"""
import pathlib, sys

import control

TASKS = {"server": ("ConnDeck-Server", "server.py", "--quiet"), "agent": ("ConnDeck-Agent", "agent.py", "")}
# повторный запуск при работающей программе ничего не делает: пульт не займёт порт, сборщик не получит замок
REGISTER = r"""$ErrorActionPreference='Stop'
$u="$env:USERDOMAIN\$env:USERNAME"
$a=New-ScheduledTaskAction -Execute $env:DESK_PYW -Argument $env:DESK_ARGS -WorkingDirectory $env:DESK_DIR
$t=@((New-ScheduledTaskTrigger -AtLogOn -User $u),(New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)))
$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable
$p=New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $env:DESK_TASK -Action $a -Trigger $t -Settings $s -Principal $p -Force | Out-Null"""


def main():
    kind = sys.argv[1] if len(sys.argv) > 1 else ""
    if kind not in TASKS:
        sys.exit(__doc__)
    name, script, flags = TASKS[kind]
    root = pathlib.Path(__file__).resolve().parent.parent
    try:
        if "--remove" in sys.argv:
            control.powershell("Unregister-ScheduledTask -TaskName $env:DESK_TASK -Confirm:$false -ErrorAction Stop", DESK_TASK=name)
            print("Убрано:", name, "(уже запущенная программа продолжает работать)")
        else:
            pyw = pathlib.Path(sys.executable).with_name("pythonw.exe")
            control.powershell(REGISTER, DESK_TASK=name, DESK_PYW=str(pyw), DESK_DIR=str(root), DESK_ARGS=f'-X utf8 "{root / "desk" / script}" {flags}'.strip())
            print("Добавлено в планировщик:", name)
    except control.Refused as e:
        sys.exit(f"Windows не выполнила команду: {e}")


if __name__ == "__main__":
    main()

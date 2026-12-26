' 无窗口静默启动 pc_power_agent.py（由 Windows 开机自启调用）
Option Explicit
Dim fso, scriptDir, shell, pyCmd, agentPath, logPath, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
agentPath = scriptDir & "\pc_power_agent.py"
logPath = scriptDir & "\pc_power_agent.log"

Set shell = CreateObject("WScript.Shell")
pyCmd = shell.ExpandEnvironmentStrings("%COLOPLAY_PYTHON%")
If pyCmd = "%COLOPLAY_PYTHON%" Or pyCmd = "" Then
    pyCmd = "pythonw.exe"
End If

cmd = """" & pyCmd & """ """ & agentPath & """ --log-file """ & logPath & """"
' 0 = 隐藏窗口, False = 不等待退出
shell.Run cmd, 0, False

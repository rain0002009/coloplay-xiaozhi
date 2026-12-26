' 无窗口静默启动 mcp_hub.py（由 Windows 开机自启调用）
Option Explicit
Dim fso, scriptDir, shell, pyCmd, hubPath, logPath, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
hubPath = scriptDir & "\mcp_hub.py"
logPath = scriptDir & "\mcp_hub.log"

Set shell = CreateObject("WScript.Shell")
pyCmd = shell.ExpandEnvironmentStrings("%COLOPLAY_PYTHON%")
If pyCmd = "%COLOPLAY_PYTHON%" Or pyCmd = "" Then
    pyCmd = "pythonw.exe"
End If

cmd = """" & pyCmd & """ """ & hubPath & """ --log-file """ & logPath & """"
shell.Run cmd, 0, False

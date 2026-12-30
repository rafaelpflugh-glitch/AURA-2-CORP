' Inicia a AURA sem janela e sem abrir o navegador (usado ao ligar o Windows).
' Para encerrar: Minha AURA > Assistente > Encerrar AURA.
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
folder = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = folder
sh.Environment("PROCESS")("NO_BROWSER") = "1"
sh.Run """" & folder & "\.venv\Scripts\python.exe"" app.py", 0, False

Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
' Open the persistent viewer through the same disabled-mode check as the launcher.
script = fso.GetParentFolderName(WScript.ScriptFullName) & "\launcher.py"
shell.Run "py -3.13 """ & script & """ --start", 0, True

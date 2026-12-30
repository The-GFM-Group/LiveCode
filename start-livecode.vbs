Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
' Delegate supervision to launcher.py so automatic and manual modes stay in one place.
script = fso.GetParentFolderName(WScript.ScriptFullName) & "\launcher.py"
shell.Run "py -3.13 """ & script & """ --hidden", 0, True

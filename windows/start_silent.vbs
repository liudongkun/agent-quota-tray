Set WshShell = CreateObject("WScript.Shell")
WshShell.Run """C:\ProgramData\anaconda3\pythonw.exe"" """ & CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName) & "\..\app.py""", 0, False

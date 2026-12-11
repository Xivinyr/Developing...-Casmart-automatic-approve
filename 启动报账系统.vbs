' Double-click to start the GUI without a command window.
Option Explicit
Dim fs, shell, project, registry, stream, entry, pythonw, command, taskError
Set fs = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
project = fs.GetParentFolderName(WScript.ScriptFullName)
registry = shell.ExpandEnvironmentStrings("%USERPROFILE%") & "\.conda\environments.txt"
pythonw = "pythonw.exe"
If fs.FileExists(registry) Then
    Set stream = fs.OpenTextFile(registry, 1)
    Do Until stream.AtEndOfStream
        entry = Trim(stream.ReadLine)
        If LCase(fs.GetFileName(entry)) = "reimbursement_auto" Then
            If fs.FileExists(entry & "\pythonw.exe") Then pythonw = entry & "\pythonw.exe"
        End If
    Loop
    stream.Close
End If
shell.CurrentDirectory = project
command = Chr(34) & pythonw & Chr(34) & " " & Chr(34) & project & "\main.py" & Chr(34)
On Error Resume Next
shell.Run command, 0, False
taskError = Err.Number
On Error GoTo 0
If taskError <> 0 Then
    MsgBox "Cannot start Python. Please check the reimbursement_auto environment.", 16, "Casmart"
End If

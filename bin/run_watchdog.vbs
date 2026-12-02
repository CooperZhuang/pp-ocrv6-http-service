' ============================================================
'  run_watchdog.vbs - Hidden watchdog tick for PP-OCRv6 HTTP service.
'
'  Runs bin\ensure_running.bat with no visible console window.
'  Called by the Windows Task Scheduler task every 5 minutes
'  (and at logon). It is idempotent: a healthy service is left
'  untouched; a dead service is started and waited for.
'
'  Launch via:  wscript.exe run_watchdog.vbs
' ============================================================

Set fso = CreateObject("Scripting.FileSystemObject")
binDir = fso.GetParentFolderName(WScript.ScriptFullName)
projectDir = fso.GetParentFolderName(binDir)

bat = binDir & "\ensure_running.bat"
If Not fso.FileExists(bat) Then
    WScript.Quit 1
End If

' window style 0 => hidden; waitOnReturn True => hold until the
' watchdog tick finishes (5 min repeat interval leaves plenty of room)
Set shell = CreateObject("WScript.Shell")
rc = shell.Run("cmd.exe /c """ & bat & """ 90", 0, True)
WScript.Quit rc

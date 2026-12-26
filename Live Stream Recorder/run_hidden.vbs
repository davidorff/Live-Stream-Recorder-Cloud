Option Explicit

Dim sh, fso, candidates, baseDir, appPath, packagedExePath, ffmpegPath, logPath, logDir, localAppData
Dim candidateDir, bestDir, bestPython, bestPythonW, bestVersion, bestScore, candidateScore, candidateVersion
Dim pythonExe, pythonW, tempDir, tempOut, tempErr, outputText, errorText
Dim commandLine, exitCode, codeText, lines, oneLine, matches, re, valueText, folderPath, launcherPath
Dim candidateCount, selected, launchArgs, argIndex, regRoots, regRoot, regOut, regErr
Dim f, subFolder, baseFolder, choice, pathValue, pathParts, pathPart

Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
Set candidates = CreateObject("Scripting.Dictionary")
candidates.CompareMode = 1

baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = baseDir
appPath = fso.BuildPath(baseDir, "app.py")
ffmpegPath = fso.BuildPath(fso.BuildPath(baseDir, "tools"), "ffmpeg.exe")

localAppData = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%")
If localAppData = "%LOCALAPPDATA%" Or localAppData = "" Or Not fso.FolderExists(localAppData) Then
  localAppData = sh.ExpandEnvironmentStrings("%APPDATA%")
End If
If localAppData = "%APPDATA%" Or localAppData = "" Or Not fso.FolderExists(localAppData) Then
  localAppData = sh.ExpandEnvironmentStrings("%TEMP%")
End If
logDir = fso.BuildPath(localAppData, "LiveStreamRecorder")
On Error Resume Next
If Not fso.FolderExists(logDir) Then fso.CreateFolder logDir
On Error GoTo 0
If fso.FolderExists(logDir) Then
  logPath = fso.BuildPath(logDir, "python_launcher_diagnostic.log")
Else
  logPath = fso.BuildPath(sh.ExpandEnvironmentStrings("%TEMP%"), "lsr_python_launcher_diagnostic.log")
End If

' V366 packaged mode: the single-file EXE carries its own Python runtime.
' Keep the legacy system-Python discovery path untouched as a compatibility fallback.
packagedExePath = fso.BuildPath(baseDir, "LiveStreamRecorder.exe")
If fso.FileExists(packagedExePath) Then
  launchArgs = Q(packagedExePath)
  For argIndex = 0 To WScript.Arguments.Count - 1
    launchArgs = launchArgs & " " & Q(WScript.Arguments(argIndex))
  Next
  Call LogLine(fso, logPath, "Launching packaged V366 executable; Python discovery skipped.")
  sh.Run launchArgs, 0, False
  WScript.Quit 0
End If

Call LogLine(fso, logPath, "===== LiveStream Recorder V210 automatic Python discovery start =====")
Call LogLine(fso, logPath, "Application directory: " & baseDir)
Call LogLine(fso, logPath, "Python discovery: registry, Python Launcher, PATH, common install folders and Runner Tool Cache.")
Call LogLine(fso, logPath, "Accepted interpreter: 64-bit CPython 3.10 or newer with pythonw, encodings, tkinter/Tcl, ssl, sqlite3 and ctypes.")

If Not fso.FileExists(appPath) Then
  Call Fatal("app.py was not found." & vbCrLf & appPath, logPath)
End If
If Not fso.FileExists(ffmpegPath) Then
  Call Fatal("tools\ffmpeg.exe was not found." & vbCrLf & ffmpegPath, logPath)
End If

tempDir = sh.ExpandEnvironmentStrings("%TEMP%")
If tempDir = "%TEMP%" Or tempDir = "" Or Not fso.FolderExists(tempDir) Then
  Call Fatal("The Windows temporary folder is unavailable.", logPath)
End If

' 1) PythonCore registry entries (current user, machine, and 32-bit view).
regRoots = Array( _
  "HKCU\Software\Python\PythonCore", _
  "HKLM\Software\Python\PythonCore", _
  "HKLM\Software\WOW6432Node\Python\PythonCore" _
)
For Each regRoot In regRoots
  regOut = fso.BuildPath(tempDir, fso.GetTempName())
  regErr = fso.BuildPath(tempDir, fso.GetTempName())
  commandLine = "cmd.exe /d /s /c " & Chr(34) & "reg.exe query " & Q(regRoot) & " /s > " & Q(regOut) & " 2> " & Q(regErr) & Chr(34)
  On Error Resume Next
  exitCode = sh.Run(commandLine, 0, True)
  On Error GoTo 0
  outputText = ReadText(fso, regOut)
  lines = Split(Replace(outputText, vbCr, ""), vbLf)
  Set re = New RegExp
  re.IgnoreCase = True
  re.Global = False
  re.Pattern = "(REG_SZ|REG_EXPAND_SZ)\s+(.+)$"
  For Each oneLine In lines
    If re.Test(CStr(oneLine)) Then
      Set matches = re.Execute(CStr(oneLine))
      valueText = Trim(matches(0).SubMatches(1))
      valueText = sh.ExpandEnvironmentStrings(valueText)
      Call AddCandidate(fso, candidates, valueText)
    End If
  Next
  SafeDelete fso, regOut
  SafeDelete fso, regErr
Next

' 2) Python Launcher, if installed. Parse every interpreter path reported by "py -0p".
launcherPath = FindLauncher(fso, sh)
If launcherPath <> "" Then
  regOut = fso.BuildPath(tempDir, fso.GetTempName())
  regErr = fso.BuildPath(tempDir, fso.GetTempName())
  commandLine = "cmd.exe /d /s /c " & Chr(34) & Q(launcherPath) & " -0p > " & Q(regOut) & " 2> " & Q(regErr) & Chr(34)
  On Error Resume Next
  exitCode = sh.Run(commandLine, 0, True)
  On Error GoTo 0
  outputText = ReadText(fso, regOut)
  lines = Split(Replace(outputText, vbCr, ""), vbLf)
  Set re = New RegExp
  re.IgnoreCase = True
  re.Global = False
  re.Pattern = "([A-Za-z]:\\.*?pythonw?\.exe)"
  For Each oneLine In lines
    If re.Test(CStr(oneLine)) Then
      Set matches = re.Execute(CStr(oneLine))
      Call AddCandidate(fso, candidates, matches(0).SubMatches(0))
    End If
  Next
  SafeDelete fso, regOut
  SafeDelete fso, regErr
  Call LogLine(fso, logPath, "Python Launcher inspected: " & launcherPath)
Else
  Call LogLine(fso, logPath, "Python Launcher not found; continuing with other discovery sources.")
End If

' 3) Every PATH directory.
pathValue = sh.ExpandEnvironmentStrings("%PATH%")
pathParts = Split(pathValue, ";")
For Each pathPart In pathParts
  pathPart = Trim(CStr(pathPart))
  If Len(pathPart) > 1 Then
    If Left(pathPart, 1) = Chr(34) And Right(pathPart, 1) = Chr(34) Then pathPart = Mid(pathPart, 2, Len(pathPart) - 2)
    Call AddCandidate(fso, candidates, pathPart)
  End If
Next

' 4) Common per-user and machine installation roots.
Call SafeAddPythonSubfolders(fso, candidates, fso.BuildPath(sh.ExpandEnvironmentStrings("%LOCALAPPDATA%"), "Programs\Python"), logPath)
Call SafeAddPythonSubfolders(fso, candidates, sh.ExpandEnvironmentStrings("%ProgramFiles%"), logPath)
Call SafeAddPythonSubfolders(fso, candidates, sh.ExpandEnvironmentStrings("%ProgramFiles(x86)%"), logPath)

' 5) GitHub Actions Runner Tool Cache. This is only one candidate source, not a required path.
baseFolder = sh.ExpandEnvironmentStrings("%RUNNER_TOOL_CACHE%")
If baseFolder <> "%RUNNER_TOOL_CACHE%" And baseFolder <> "" Then
  Call AddRunnerPythonFolders(fso, candidates, fso.BuildPath(baseFolder, "Python"))
End If
baseFolder = fso.BuildPath(sh.ExpandEnvironmentStrings("%USERPROFILE%"), "actions-runner\_work\_tool\Python")
Call AddRunnerPythonFolders(fso, candidates, baseFolder)

candidateCount = candidates.Count
Call LogLine(fso, logPath, "Unique Python candidate directories found: " & CStr(candidateCount))

' Test every candidate. Select the highest compatible version; do not trust path/name alone.
bestScore = -1
bestDir = ""
bestPython = ""
bestPythonW = ""
bestVersion = ""
For Each candidateDir In candidates.Keys
  pythonExe = fso.BuildPath(CStr(candidateDir), "python.exe")
  pythonW = fso.BuildPath(CStr(candidateDir), "pythonw.exe")
  Call LogLine(fso, logPath, "Checking candidate: " & CStr(candidateDir))
  If fso.FileExists(pythonExe) And fso.FileExists(pythonW) Then
    candidateScore = -1
    candidateVersion = ""
    If ProbeCandidate(fso, sh, tempDir, pythonExe, pythonW, candidateScore, candidateVersion, logPath) Then
      Call LogLine(fso, logPath, "PASS candidate: Python " & candidateVersion & " x64; " & pythonW)
      If candidateScore > bestScore Then
        bestScore = candidateScore
        bestDir = CStr(candidateDir)
        bestPython = pythonExe
        bestPythonW = pythonW
        bestVersion = candidateVersion
      End If
    Else
      Call LogLine(fso, logPath, "REJECT candidate: " & CStr(candidateDir) & " (failed version, architecture, standard-library, Tcl/Tk or pythonw validation).")
    End If
  Else
    Call LogLine(fso, logPath, "REJECT candidate: python.exe or pythonw.exe is missing.")
  End If
Next

If bestScore < 0 Then
  Call LogLine(fso, logPath, "No usable 64-bit CPython 3.10+ installation was found.")
  choice = MsgBox( _
    U16("C0AC C6A9") & " " & U16("AC00 B2A5") & " Python" & U16("C744") & " " & U16("CC3E C9C0") & " " & U16("BABB D588 C2B5 B2C8 B2E4") & "." & vbCrLf & vbCrLf & _
    "LiveStream Recorder" & U16("C5D0 B294") & " 64" & U16("BE44 D2B8") & " CPython 3.10 " & U16("C774 C0C1") & U16("C774") & " " & U16("D544 C694 D569 B2C8 B2E4") & "." & vbCrLf & _
    "Python 3.15.2 x64 " & U16("C124 CE58 B97C") & " " & U16("AD8C C7A5 D569 B2C8 B2E4") & "." & vbCrLf & vbCrLf & _
    "Python " & U16("ACF5 C2DD") & " Windows " & U16("B2E4 C6B4 B85C B4DC") & " " & U16("D398 C774 C9C0 B97C") & " " & U16("C5EC C2DC ACA0 C2B5 B2C8 AE4C") & "?" & vbCrLf & _
    U16("C124 CE58") & " " & U16("D6C4") & " LSR" & U16("C744") & " " & U16("B2E4 C2DC") & " " & U16("C2E4 D589 D574") & " " & U16("C8FC C138 C694") & "." & vbCrLf & vbCrLf & _
    U16("C9C4 B2E8") & " " & U16("B85C ADF8") & ": " & logPath, _
    vbYesNo + vbExclamation + vbDefaultButton1, _
    "LiveStream Recorder - Python " & U16("C124 CE58 D544 C694"))
  If choice = vbYes Then
    sh.Run "https://www.python.org/downloads/windows/", 1, False
  End If
  WScript.Quit 2
End If

Call LogLine(fso, logPath, "SELECTED Python " & bestVersion & " x64")
Call LogLine(fso, logPath, "SELECTED python.exe: " & bestPython)
Call LogLine(fso, logPath, "SELECTED pythonw.exe: " & bestPythonW)
Call LogLine(fso, logPath, "Launching app.py with -E -s. No PATH or registry settings are modified.")

If sh.ExpandEnvironmentStrings("%LSR_LAUNCHER_TEST%") = "1" Then
  Call LogLine(fso, logPath, "LAUNCHER TEST MODE: discovery and interpreter probes passed; GUI launch skipped.")
  WScript.Quit 0
End If

launchArgs = ""
For argIndex = 0 To WScript.Arguments.Count - 1
  launchArgs = launchArgs & " " & Q(WScript.Arguments(argIndex))
Next
sh.Run Q(bestPythonW) & " -E -s " & Q(appPath) & launchArgs, 0, False
WScript.Quit 0

Sub AddCandidate(fs, dict, value)
  Dim p, nameOnly, parentPath, key
  p = Trim(CStr(value))
  If p = "" Then Exit Sub
  If Left(p, 1) = Chr(34) And Right(p, 1) = Chr(34) Then p = Mid(p, 2, Len(p) - 2)
  p = Replace(p, "/", "\")
  If InStr(1, LCase(p), "python.exe", vbTextCompare) > 0 Or InStr(1, LCase(p), "pythonw.exe", vbTextCompare) > 0 Then
    On Error Resume Next
    p = fs.GetParentFolderName(p)
    On Error GoTo 0
  End If
  If p = "" Then Exit Sub
  If Not fs.FolderExists(p) Then Exit Sub
  On Error Resume Next
  p = fs.GetAbsolutePathName(p)
  On Error GoTo 0
  Do While Len(p) > 3 And Right(p, 1) = "\"
    p = Left(p, Len(p) - 1)
  Loop
  key = LCase(p)
  If Not dict.Exists(key) Then dict.Add key, p
End Sub

Sub SafeAddPythonSubfolders(fs, dict, rootPath, logFile)
  Dim scanErrorNumber, scanErrorDescription
  On Error Resume Next
  Err.Clear
  Call AddPythonSubfolders(fs, dict, rootPath)
  scanErrorNumber = Err.Number
  scanErrorDescription = Err.Description
  If scanErrorNumber <> 0 Then
    Call LogLine(fs, logFile, "WARNING: Skipped optional Python folder scan: " & rootPath & " (0x" & Hex(scanErrorNumber) & " - " & scanErrorDescription & ")")
    Err.Clear
  End If
  On Error GoTo 0
End Sub

Sub AddPythonSubfolders(fs, dict, rootPath)
  Dim root, sf
  If rootPath = "" Or rootPath = "%ProgramFiles%" Or rootPath = "%ProgramFiles(x86)%" Then Exit Sub
  If Not fs.FolderExists(rootPath) Then Exit Sub
  On Error Resume Next
  Set root = fs.GetFolder(rootPath)
  For Each sf In root.SubFolders
    If InStr(1, sf.Name, "python", vbTextCompare) > 0 Then
      Call AddCandidate(fs, dict, sf.Path)
    End If
  Next
  On Error GoTo 0
End Sub

Sub AddRunnerPythonFolders(fs, dict, rootPath)
  Dim root, versionFolder, x64Folder
  If rootPath = "" Or Not fs.FolderExists(rootPath) Then Exit Sub
  On Error Resume Next
  Set root = fs.GetFolder(rootPath)
  For Each versionFolder In root.SubFolders
    x64Folder = fs.BuildPath(versionFolder.Path, "x64")
    If fs.FolderExists(x64Folder) Then Call AddCandidate(fs, dict, x64Folder)
    Call AddCandidate(fs, dict, versionFolder.Path)
  Next
  On Error GoTo 0
End Sub

Function FindLauncher(fs, shell)
  Dim pathText, parts, part, candidate, launcher
  FindLauncher = ""
  pathText = shell.ExpandEnvironmentStrings("%PATH%")
  parts = Split(pathText, ";")
  For Each part In parts
    part = Trim(CStr(part))
    If Len(part) > 1 Then
      If Left(part, 1) = Chr(34) And Right(part, 1) = Chr(34) Then part = Mid(part, 2, Len(part) - 2)
      candidate = fs.BuildPath(part, "py.exe")
      If fs.FileExists(candidate) Then
        FindLauncher = candidate
        Exit Function
      End If
    End If
  Next
  candidate = fs.BuildPath(shell.ExpandEnvironmentStrings("%LOCALAPPDATA%"), "Programs\Python\Launcher\py.exe")
  If fs.FileExists(candidate) Then
    FindLauncher = candidate
    Exit Function
  End If
  candidate = fs.BuildPath(shell.ExpandEnvironmentStrings("%WINDIR%"), "py.exe")
  If fs.FileExists(candidate) Then FindLauncher = candidate
End Function

Function ProbeCandidate(fs, shell, tempPath, pyExe, pywExe, ByRef score, ByRef versionText, logFile)
  Dim outPath, errPath, probeCode, cmd, rc, outText, errText, arr, line, reProbe, m
  Dim maj, min, pat, bits, pywCode, qCmd
  ProbeCandidate = False
  score = -1
  versionText = ""
  outPath = fs.BuildPath(tempPath, fs.GetTempName())
  errPath = fs.BuildPath(tempPath, fs.GetTempName())
  probeCode = "import sys,struct,encodings,tkinter,ssl,sqlite3,ctypes; t=tkinter.Tcl(); assert sys.version_info[0]==3 and sys.version_info[:2]>=(3,10); assert struct.calcsize('P')*8==64; print('LSR_PYTHON_OK|%d|%d|%d|%d' % (sys.version_info[0],sys.version_info[1],sys.version_info[2],struct.calcsize('P')*8))"
  cmd = "cmd.exe /d /s /c " & Chr(34) & Chr(34) & pyExe & Chr(34) & " -I -c " & Chr(34) & probeCode & Chr(34) & " > " & Chr(34) & outPath & Chr(34) & " 2> " & Chr(34) & errPath & Chr(34) & Chr(34)
  On Error Resume Next
  Err.Clear
  rc = shell.Run(cmd, 0, True)
  If Err.Number <> 0 Then
    Call LogLine(fs, logFile, "Probe start error for " & pyExe & ": " & Err.Description)
    Err.Clear
    On Error GoTo 0
    SafeDelete fs, outPath
    SafeDelete fs, errPath
    Exit Function
  End If
  On Error GoTo 0
  outText = Replace(ReadText(fs, outPath), vbCr, "")
  errText = ReadText(fs, errPath)
  SafeDelete fs, outPath
  SafeDelete fs, errPath
  arr = Split(outText, vbLf)
  maj = -1 : min = -1 : pat = -1 : bits = -1
  For Each line In arr
    line = Trim(CStr(line))
    If Left(line, 14) = "LSR_PYTHON_OK|" Then
      m = Split(line, "|")
      If UBound(m) >= 4 Then
        maj = CInt(m(1)) : min = CInt(m(2)) : pat = CInt(m(3)) : bits = CInt(m(4))
      End If
    End If
  Next
  If rc <> 0 Or maj <> 3 Or min < 10 Or bits <> 64 Then
    If Trim(errText) <> "" Then Call LogLine(fs, logFile, "Console probe details: " & Left(Replace(Replace(errText, vbCr, " "), vbLf, " | "), 700))
    Exit Function
  End If

  pywCode = "import sys,struct,encodings,tkinter,ssl,sqlite3,ctypes; t=tkinter.Tcl(); assert sys.version_info[:3]==(" & CStr(maj) & "," & CStr(min) & "," & CStr(pat) & "); assert struct.calcsize('P')*8==64"
  qCmd = Q(pywExe) & " -I -c " & Q(pywCode)
  On Error Resume Next
  Err.Clear
  rc = shell.Run(qCmd, 0, True)
  If Err.Number <> 0 Then
    Call LogLine(fs, logFile, "pythonw probe start error for " & pywExe & ": " & Err.Description)
    Err.Clear
    On Error GoTo 0
    Exit Function
  End If
  On Error GoTo 0
  If rc <> 0 Then Exit Function

  score = maj * 1000000 + min * 1000 + pat
  versionText = CStr(maj) & "." & CStr(min) & "." & CStr(pat)
  ProbeCandidate = True
End Function

Function ReadText(fs, filePath)
  Dim inputFile
  ReadText = ""
  If Not fs.FileExists(filePath) Then Exit Function
  On Error Resume Next
  Set inputFile = fs.OpenTextFile(filePath, 1, False, 0)
  If Err.Number = 0 Then
    ReadText = inputFile.ReadAll
    inputFile.Close
  End If
  Err.Clear
  On Error GoTo 0
End Function

Sub SafeDelete(fs, filePath)
  On Error Resume Next
  If fs.FileExists(filePath) Then fs.DeleteFile filePath, True
  Err.Clear
  On Error GoTo 0
End Sub

Sub LogLine(fs, filePath, message)
  Dim outputFile
  On Error Resume Next
  Set outputFile = fs.OpenTextFile(filePath, 8, True, -1)
  If Err.Number = 0 Then
    outputFile.WriteLine Now & "  " & message
    outputFile.Close
  End If
  Err.Clear
  On Error GoTo 0
End Sub

Sub Fatal(message, logFile)
  Call LogLine(fso, logFile, "FATAL: " & message)
  MsgBox message & vbCrLf & vbCrLf & "Diagnostic log: " & logFile, vbCritical, "LiveStream Recorder V210"
  WScript.Quit 1
End Sub

Function U16(codeList)
  Dim codeItems, codeItem
  U16 = ""
  codeItems = Split(Trim(CStr(codeList)), " ")
  For Each codeItem In codeItems
    If codeItem <> "" Then U16 = U16 & ChrW(CLng("&H" & codeItem))
  Next
End Function

Function Q(value)
  Q = Chr(34) & Replace(CStr(value), Chr(34), Chr(34) & Chr(34)) & Chr(34)
End Function

@echo off
rem Cat and mouse WITHOUT the boards: the computer mouse is the paper mouse, Space = START.
rem The game opens in the browser (http://localhost:8765). Close this window to stop it.
cd /d "%~dp0"
set "NEED=json"
set "ARGS=--sim"
call :findpython
if not defined PY goto nopython
echo Python: %PY%
%PY% laptop\cat_cheese_web.py %ARGS%
goto end

:findpython
rem Finds a Python that can "import %NEED%": first the usual commands, then Anaconda /
rem Miniconda folders, then the Python that a PowerShell window (like the VS Code terminal) uses.
set "PY="
python -c "import %NEED%" >nul 2>&1 && set "PY=python" && exit /b
py -c "import %NEED%" >nul 2>&1 && set "PY=py" && exit /b
for %%P in ("%USERPROFILE%\anaconda3\python.exe" "%USERPROFILE%\miniconda3\python.exe" "%LOCALAPPDATA%\anaconda3\python.exe" "C:\ProgramData\anaconda3\python.exe" "C:\ProgramData\miniconda3\python.exe") do (
  if exist %%P (
    %%P -c "import %NEED%" >nul 2>&1 && set "PY=%%P" && exit /b
  )
)
powershell -NoLogo -Command "python -c 'import %NEED%'" >nul 2>&1 && set "PY=powershell -NoLogo -Command python" && exit /b
exit /b

:nopython
echo.
echo Could not find a Python with %NEED%.
echo Start the game from the VS Code terminal instead:
echo     python laptop\cat_cheese_web.py %ARGS%
echo.
:end
pause

@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0btnvenv\Scripts\python.exe" (
  "%~dp0btnvenv\Scripts\python.exe" -c "import PIL" >nul 2>nul
  if errorlevel 1 (
    echo Installing Pillow into btnvenv...
    "%~dp0btnvenv\Scripts\python.exe" -m pip install Pillow
    if errorlevel 1 goto :install_error
  )
  "%~dp0btnvenv\Scripts\python.exe" "%~dp0b2s_to_nixie.py" %*
  if errorlevel 1 goto :run_error
  exit /b 0
)

where py >nul 2>nul
if not errorlevel 1 (
  py -3 -c "import PIL" >nul 2>nul
  if errorlevel 1 (
    echo Installing Pillow for the selected Python 3 installation...
    py -3 -m pip install Pillow
    if errorlevel 1 goto :install_error
  )
  py -3 "%~dp0b2s_to_nixie.py" %*
  if errorlevel 1 goto :run_error
  exit /b 0
)
where python >nul 2>nul
if not errorlevel 1 (
  python -c "import PIL" >nul 2>nul
  if errorlevel 1 (
    echo Installing Pillow for Python...
    python -m pip install Pillow
    if errorlevel 1 goto :install_error
  )
  python "%~dp0b2s_to_nixie.py" %*
  if errorlevel 1 goto :run_error
  exit /b 0
)
echo Python 3 was not found. Install Python 3 from python.org, then run this again.
pause
exit /b 1
:install_error
echo Pillow installation failed. Try: py -3 -m pip install Pillow
pause
exit /b 1
:run_error
echo The utility reported an error above.
pause
exit /b 1
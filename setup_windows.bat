@echo off
REM ---------------------------------------------------------------------------
REM  ZamPredict - Windows setup helper
REM  Creates the virtual environment and installs dependencies.
REM  Run by double-clicking, or from a Command Prompt in this folder.
REM ---------------------------------------------------------------------------
setlocal
cd /d "%~dp0"

echo.
echo  ================================================================
echo   ZamPredict setup
echo  ================================================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo  [X] Python was not found on your PATH.
    echo      Install Python 3.11 or 3.12 from python.org and tick
    echo      "Add python.exe to PATH" during installation.
    goto :end
)

for /f "tokens=2" %%v in ('python --version 2^>^&1') do set PYVER=%%v
echo  [1/4] Found Python %PYVER%
echo %PYVER% | findstr /r "^3\.1[012]\." >nul
if errorlevel 1 (
    echo.
    echo  [!] ZamPredict is verified on Python 3.10, 3.11 and 3.12.
    echo      Python 3.13+ has no prebuilt wheels for psycopg2 or prophet yet,
    echo      so installation will probably fail. Consider installing 3.12.
    echo.
    choice /m "  Continue anyway"
    if errorlevel 2 goto :end
)

if exist ".venv\Scripts\activate.bat" (
    echo  [2/4] Virtual environment already exists - reusing it
) else (
    echo  [2/4] Creating the virtual environment in .venv ...
    python -m venv .venv
    if errorlevel 1 (
        echo  [X] Could not create the virtual environment.
        goto :end
    )
)

echo  [3/4] Upgrading pip ...
call ".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet

echo  [4/4] Installing dependencies - this takes several minutes ...
call ".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo  [!] Some packages failed to install.
    echo      If the failure mentions "prophet" or "cmdstanpy", that is not fatal:
    echo      ZamPredict falls back to its own statistical forecasting kernel.
    echo      Retry without it:
    echo          .venv\Scripts\python.exe -m pip install -r requirements.txt --no-deps prophet
    echo.
)

echo.
echo  ================================================================
echo   Dependencies installed.
echo.
echo   Next steps:
echo     1. Install PostgreSQL and create a database called "zampredict"
echo     2. Copy .env.example to .env and set DATABASE_URL and SECRET_KEY
echo     3. Run these commands:
echo.
echo          .venv\Scripts\activate
echo          flask bootstrap
echo          python run.py
echo.
echo     4. Open http://localhost:5000 and click "Create an account".
echo        The installation starts empty - you sign up, add your business,
echo        then import your sales at Data ^> Import.
echo.
echo     Optional: to send password-reset emails, fill in the MAIL_ block in
echo     .env and check it with:  flask mail-test --to you@example.com
echo     Guide: docs\EMAIL_SETUP.md
echo  ================================================================
echo.

:end
pause
endlocal
